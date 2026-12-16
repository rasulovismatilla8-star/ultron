"""Сценарии «давай программировать» и «создаём видео».

Программирование:
  1) открывает VS Code (или переключает на него);
  2) в фоне ставит недостающие расширения из настройки VSCODE_EXTENSIONS (Claude Code, Python, Prettier…);
  3) спрашивает, какую папку открыть (предлагает последние проекты) — следующий ответ пользователя
     перехватывается здесь (answer());
  4) открывает папку и панель Claude Code (ссылка vscode://anthropic.claude-code/open).

Видео: открывает Claude Desktop — там видео делается с Claude и его скиллами.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import config

log = logging.getLogger("altron.devflow")
CREATE_NO_WINDOW = 0x08000000
CLAUDE_URI = "vscode://anthropic.claude-code/open"
CLAUDE_DESKTOP_ID = "AnthropicPBC.Claude_fnn82j28hfe8t!Claude"

CODE_RE = re.compile(
    r"(давай|давайте|будем|начн[её]м|пора|хочу|го|погнали|поехали)\s+(по)?(программировать|кодить|писать код|"
    r"покодим|программируем|кодим)|^(программируем|кодим|покодим)\b|"
    r"(включи|запусти|открой)\s+(режим\s+)?программировани\w*|"
    r"(включи|запусти)\s+режим\s+(разработ\w+|кодинга)|let'?s (code|program)", re.I)
VIDEO_RE = re.compile(
    r"(созда[её]м|создадим|сделаем|делаем|давай\w*\s+(созда\w*|дела\w*|монтир\w*|сдела\w*)|хочу\s+(созда\w*|сдела\w*)|"
    r"будем\s+(созда\w*|дела\w*|монтир\w*)|монтируем)\s+(\w+\s+)?(видео|ролик\w*|клип\w*|видос\w*)|"
    r"режим\s+видео|let'?s make (a )?video", re.I)
CANCEL_RE = re.compile(r"^(отмена|отмени|не надо|никакую|потом|ничего|забудь|стоп)\b", re.I)

_pending: dict = {}


# ---------------------------------------------------------------- распознавание

def wants_code(text: str) -> bool:
    t = _clean(text)
    return bool(CODE_RE.search(t)) and len(t.split()) <= 9


def wants_video(text: str) -> bool:
    t = _clean(text)
    return bool(VIDEO_RE.search(t)) and len(t.split()) <= 10


def pending() -> bool:
    if _pending and time.time() > _pending.get("until", 0):
        _pending.clear()
    return bool(_pending)


def _clean(text: str) -> str:
    t = (text or "").lower().replace("ё", "е").strip(" .!?,")
    return re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", t)


# ---------------------------------------------------------------- VS Code

def code_cli() -> str | None:
    import agent
    exe = agent.vscode_exe()
    if not exe:
        return None
    cli = Path(exe).parent / "bin" / "code.cmd"
    return str(cli) if cli.exists() else exe


def _code_env():
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    return env


def wanted_extensions() -> list[str]:
    raw = config.get("VSCODE_EXTENSIONS") or ""
    return [x.strip() for x in re.split(r"[,\s;]+", raw) if x.strip()]


def installed_extensions() -> set[str]:
    cli = code_cli()
    if not cli:
        return set()
    try:
        out = subprocess.run([cli, "--list-extensions"], capture_output=True, text=True, timeout=30,
                             creationflags=CREATE_NO_WINDOW, env=_code_env()).stdout
        return {x.strip().lower() for x in out.splitlines() if x.strip()}
    except Exception as e:
        log.warning("list extensions failed: %s", e)
        return set()


def ensure_extensions(missing: list[str]):
    """Ставим недостающие расширения по одному в фоне (VS Code подхватит их сам)."""
    cli = code_cli()
    if not cli or not missing:
        return

    def run():
        for ext in missing:
            try:
                r = subprocess.run([cli, "--install-extension", ext], capture_output=True, text=True, timeout=300,
                                   creationflags=CREATE_NO_WINDOW, env=_code_env())
                log.info("install %s: %s", ext, (r.stdout or r.stderr).strip()[-160:])
            except Exception as e:
                log.warning("install %s failed: %s", ext, e)
    threading.Thread(target=run, name="vscode-ext", daemon=True).start()


def recent_folders(n: int = 5) -> list[Path]:
    """Последние проекты: из VS Code (окна и бэкапы) и из памяти Альтрона, без временных папок."""
    out: list[Path] = []

    def add(p):
        try:
            p = Path(p)
        except Exception:
            return
        s = str(p).lower()
        if "\\temp\\" in s or "\\appdata\\" in s or not p.is_dir():
            return
        if all(str(q).lower() != s for q in out):
            out.append(p)

    def from_uri(u):
        if u and u.startswith("file:"):
            path = unquote(urlparse(u).path).lstrip("/")
            add(path.replace("/", "\\"))

    try:
        st = json.loads((Path(os.environ["APPDATA"]) / "Code" / "User" / "globalStorage" / "storage.json")
                        .read_text(encoding="utf-8"))
        ws = st.get("windowsState") or {}
        for w in [ws.get("lastActiveWindow") or {}] + list(ws.get("openedWindows") or []):
            from_uri(w.get("folder"))
        for f in (st.get("backupWorkspaces") or {}).get("folders", []):
            from_uri(f.get("folderUri"))
    except Exception as e:
        log.debug("vscode storage: %s", e)
    try:
        import planner
        for i in planner.projects():
            add(i["path"])
    except Exception:
        pass
    return out[:n]


ORDINALS = {"перв": 0, "один": 0, "1": 0, "втор": 1, "два": 1, "2": 1, "трет": 2, "три": 2, "3": 2,
            "четв": 3, "четыре": 3, "4": 3, "пят": 4, "пять": 4, "5": 4, "последн": 0}
PLACES = {"рабоч": "Desktop", "стол": "Desktop", "документ": "Documents", "загрузк": "Downloads"}


def _search_roots() -> list[Path]:
    h = Path.home()
    roots = [h, h / "Desktop", h / "Documents", h / "Documents" / "ULTRON", h / "Downloads", h / "source" / "repos",
             h / "Projects", h / "OneDrive" / "Desktop", h / "OneDrive" / "Documents"]
    return [r for r in roots if r.is_dir()]


def find_folder(answer: str, options: list[Path]) -> Path | None:
    t = _clean(answer)
    t = re.sub(r"^(открой|давай|возьми|выбираю|папк\w*|проект\w*|в|на)\s+", "", t)
    t = re.sub(r"^(открой|папк\w*|проект\w*)\s+", "", t).strip(" «»\"'")
    if not t:
        return None
    m = re.match(r"^[a-z]:\\", t)
    if m and Path(answer.strip(" «»\"'")).is_dir():
        return Path(answer.strip(" «»\"'"))
    words = t.split()
    if len(words) <= 3:
        for k, i in ORDINALS.items():
            if any(w.startswith(k) or w == k for w in words) and i < len(options):
                return options[i]
    key = re.sub(r"[\s_\-.]+", "", t)

    def norm(s):
        return re.sub(r"[\s_\-.]+", "", s.lower().replace("ё", "е"))
    lat_key = _ru2lat(key)                               # «ультрон» → «ultron»
    for p in options:
        n = norm(p.name)
        if n in (key, lat_key) or (len(key) >= 3 and (key in n or n in key or lat_key in n)):
            return p
    for k, sub in PLACES.items():
        if t.startswith(k) and (Path.home() / sub).is_dir():
            return Path.home() / sub
    # латиница, сказанная по-русски: «пицца шоп» → pizza_shop
    try:
        import pronounce
        lat = {p: norm(" ".join(pronounce.english_word(w) for w in re.split(r"[\s_\-.]+", p.name) if w))
               for r in _search_roots() for p in _subdirs(r)}
    except Exception:
        lat = {}
    for r in _search_roots():
        for p in _subdirs(r):
            if norm(p.name) in (key, lat_key) or lat.get(p) == key:
                return p
    for r in _search_roots():
        for p in _subdirs(r):
            if len(key) >= 4 and (key in norm(p.name) or (lat.get(p) and key in lat[p])):
                return p
    return None


_RU2LAT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                   ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                    "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def _ru2lat(s: str) -> str:
    return "".join(_RU2LAT.get(c, c) for c in s)


def _subdirs(root: Path) -> list[Path]:
    try:
        return [p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "$"))
                and p.name.lower() not in ("appdata", "node_modules", "__pycache__")]
    except Exception:
        return []


def open_folder_with_claude(folder: Path) -> bool:
    cli = code_cli()
    if not cli:
        return False
    subprocess.Popen([cli, "-n", str(folder)], env=_code_env(), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    try:
        import planner
        planner.note_project(str(folder), "devflow")
    except Exception:
        pass

    def claude_panel():
        # ждём, пока окно с папкой появится и станет активным, затем открываем Claude Code в нём
        import actions
        actions.wait_window((), title_part=folder.name, timeout=20)
        time.sleep(2.5)
        try:
            os.startfile(CLAUDE_URI)
        except Exception as e:
            log.warning("claude code panel: %s", e)
    threading.Thread(target=claude_panel, daemon=True).start()
    return True


# ---------------------------------------------------------------- сценарии

def start_coding() -> str:
    """«Давай программировать» → VS Code + расширения + вопрос про папку."""
    cli = code_cli()
    if not cli:
        return "[concern] VS Code на этом компьютере не нашёл. Установите его — и я всё подготовлю."
    import actions
    h = None
    try:
        h = actions.find_window(("code.exe",))
    except Exception:
        pass
    if h:
        actions.focus(h)
    else:
        subprocess.Popen([cli], env=_code_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=CREATE_NO_WINDOW)
    have = installed_extensions()
    missing = [e for e in wanted_extensions() if e.lower() not in have]
    ensure_extensions(missing)
    opts = recent_folders()
    _pending.clear()
    _pending.update({"kind": "folder", "options": [str(p) for p in opts], "until": time.time() + 180, "tries": 0})
    ext = (f" Доустанавливаю расширения: {', '.join(e.split('.')[-1] for e in missing)}." if missing
           else " Расширения на месте, Claude Code подключён.")
    if opts:
        names = ", ".join(f"«{p.name}»" for p in opts[:4])
        ask = f" Какую папку открываем? Последние: {names}. Или назови другую."
    else:
        ask = " Какую папку открываем? Назови её."
    return "[calm] VS Code открыт." + ext + ask


def answer(text: str) -> str | None:
    """Ответ на «какую папку открываем?». None — ответ не про папку (вопрос снят, обрабатываем как обычно)."""
    if not pending():
        return None
    if CANCEL_RE.search(_clean(text)):
        _pending.clear()
        return "[calm] Хорошо, папку не открываю. VS Code в вашем распоряжении."
    opts = [Path(p) for p in _pending.get("options", [])]
    folder = find_folder(text, opts)
    if folder is None:
        _pending["tries"] = _pending.get("tries", 0) + 1
        if _pending["tries"] >= 2 or len(_clean(text).split()) > 6:
            _pending.clear()
            return None if len(_clean(text).split()) > 6 else \
                "[concern] Не нашёл такую папку. Скажите «открой папку …» с точным названием — и я открою."
        return "[curious] Не нашёл такую папку. Повторите название — или скажите «первую», «вторую»."
    _pending.clear()
    if not open_folder_with_claude(folder):
        return "[concern] VS Code не запустился."
    return f"[proud] Открываю «{folder.name}» и подключаю Claude Code. Можно начинать."


def start_video() -> str:
    try:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{config.get('CLAUDE_DESKTOP_APP') or CLAUDE_DESKTOP_ID}"],
                         creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        log.warning("claude desktop: %s", e)
        return "[concern] Не получилось открыть Claude Desktop."
    return ("[joy] Открываю Claude Desktop. Опишите там, какое видео нужно, — Claude соберёт его со скиллами: "
            "монтаж, анимация, озвучка.")
