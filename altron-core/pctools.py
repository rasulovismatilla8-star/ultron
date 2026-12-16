"""Полный доступ к компьютеру для задач Ультрона: файлы, терминал, VS Code, Zoom, экран, мышь и клавиатура.

Что безопасно — делает сам. Что можно потерять безвозвратно — спрашивает «да/нет»:
удаление (и то в Корзину), опасные команды терминала (удаление, форматирование, реестр, выключение,
force-push…). Перезаписанный файл всегда сначала копируется в %APPDATA%\\ALTRON\\backups.
Пароли, оплату и покупки Ультрон за человека не вводит и не подтверждает (см. правила задачи).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import config

log = logging.getLogger("altron.pctools")
HOME = Path.home()
BACKUPS = config.DATA / "backups"
MAX_READ = 40_000

# команды терминала, после которых не отменить — только с подтверждением
RISKY_CMD = re.compile(
    r"\b(rm|rmdir|rd|del|erase|Remove-Item|ri|format|diskpart|bcdedit|cipher|takeown|icacls|reg\s+(delete|add)|"
    r"Remove-ItemProperty|Set-ItemProperty|shutdown|Stop-Computer|Restart-Computer|Stop-Process|taskkill|"
    r"net\s+user|Set-ExecutionPolicy|sc\s+(delete|stop|config)|Uninstall|winget\s+uninstall|"
    r"Clear-Content|Clear-RecycleBin|mkfs|dd\s+if=)\b"
    r"|git\s+(push\s+.*(--force|-f)\b|reset\s+--hard|clean\s+-\w*f|branch\s+-D)|npm\s+publish|>\s*[A-Za-z]:\\\\",
    re.I)


def _res(*a, **k):
    from tools import Result
    return Result(*a, **k)


def resolve(path: str, base: str = "") -> Path:
    """Путь от человека → абсолютный: «~/x», «%USERPROFILE%», «Рабочий стол/x», относительный — от проекта."""
    p = (path or "").strip().strip("\"'«»")
    p = os.path.expandvars(p)
    aliases = {"рабочий стол": "Desktop", "desktop": "Desktop", "загрузки": "Downloads", "downloads": "Downloads",
               "документы": "Documents", "documents": "Documents"}
    first = re.split(r"[\\/]", p, 1)
    if first and first[0].lower() in aliases:
        p = str(HOME / aliases[first[0].lower()] / (first[1] if len(first) > 1 else ""))
    q = Path(p).expanduser()
    if not q.is_absolute():
        root = Path(base) if base else (current_project() or _workspace())
        q = root / q
    return q.resolve()


def _workspace() -> Path:
    import agent
    return agent.workspace()


def current_project() -> Path | None:
    """Папка проекта, открытого сейчас в VS Code. Одноимённых папок может быть несколько —
    берём ту, где лежит открытый файл; иначе — последнюю открывавшуюся."""
    try:
        import context
        import filesearch
        import planner
        projs = context.vscode_projects()
        if not projs:
            return None
        top = sorted(projs, key=lambda x: not x["active"])[0]
        name, file = top["project"].lower(), (top["file"] or "").lower()
        cands = []
        for p in planner.projects():
            path = p.get("path") if isinstance(p, dict) else None
            if path and Path(path).name.lower() == name and Path(path).is_dir():
                cands.append(path)
        filesearch.INDEX.ensure(wait=3)
        snap = filesearch.INDEX.snapshot()
        for nm, path, is_dir, mt, _s in sorted(snap, key=lambda it: -it[3]):
            if is_dir and os.path.basename(path).lower() == name and "node_modules" not in path.lower() \
                    and path not in cands:
                cands.append(path)
        if not cands:
            return None
        if file:
            for c in cands:
                pref = c.lower().rstrip("\\") + "\\"
                if any(not d and os.path.basename(pth).lower() == file and pth.lower().startswith(pref)
                       for _n, pth, d, _m, _z in snap):
                    return Path(c)
        exact = [c for c in cands if Path(c).name == top["project"]]   # заголовок VS Code пишет имя папки как есть
        return Path((exact or cands)[0])
    except Exception as e:
        log.debug("current_project: %s", e)
    return None


def _backup(p: Path) -> Path | None:
    if not p.is_file():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dst = BACKUPS / f"{time.strftime('%Y%m%d-%H%M%S')}_{p.name}"
    shutil.copy2(p, dst)
    return dst


# ---------------------------------------------------------------- файлы

def t_write_file(path: str, content: str = "", open_in_vscode: bool = True, append: bool = False):
    p = resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    bak = _backup(p) if p.exists() and not append else None
    with open(p, "a" if append else "w", encoding="utf-8", newline="\n") as f:
        f.write(content or "")
    ok = p.exists()
    if open_in_vscode:
        vscode_open(str(p))
    note = f" (старая версия сохранена: {bak})" if bak else ""
    return _res(f"записан файл {p} ({p.stat().st_size} байт){note}", ok,
                f"📝 {'Дописал' if append else 'Записал'} {p.name}" + (" — открыт в VS Code" if open_in_vscode else "") + "\n",
                {"path": str(p)})


def t_read_file(path: str):
    p = resolve(path)
    if not p.is_file():
        return _res(f"файла нет: {p}", False, f"⚠ Нет файла {p.name}\n")
    import codehelp
    text = codehelp.read_file(str(p))
    return _res(f"{p}:\n{text[:MAX_READ]}", True, f"📖 Прочитал {p.name}\n")


def t_list_folder(path: str = ""):
    p = resolve(path or ".")
    if not p.is_dir():
        return _res(f"папки нет: {p}", False, f"⚠ Нет папки {p}\n")
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:200]
    lines = [("📁 " if x.is_dir() else "   ") + x.name for x in items if x.name not in ("node_modules", ".git", "__pycache__")]
    return _res(f"{p}:\n" + "\n".join(lines), True, f"📂 {p.name}: {len(lines)} шт.\n")


def t_make_folder(path: str):
    p = resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    return _res(f"папка готова: {p}", p.is_dir(), f"📁 Создал папку {p.name}\n", {"path": str(p)})


def t_move(src: str, dst: str):
    a, b = resolve(src), resolve(dst)
    if not a.exists():
        return _res(f"нет такого: {a}", False, f"⚠ Нет {a.name}\n")
    if b.is_dir():
        b = b / a.name
    b.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(a), str(b))
    return _res(f"перемещено: {a} → {b}", b.exists(), f"➡ {a.name} → {b.parent.name}\n")


def t_delete(path: str):
    """В Корзину (можно восстановить), не насовсем."""
    p = resolve(path)
    if not p.exists():
        return _res(f"нет такого: {p}", False, f"⚠ Нет {p.name}\n")

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]
    op = SHFILEOPSTRUCTW(None, 3, str(p) + "\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    ok = rc == 0 and not p.exists()
    return _res(f"в Корзине: {p}" if ok else f"не удалось удалить {p} (код {rc})", ok, f"🗑 {p.name} → Корзина\n")


# ---------------------------------------------------------------- терминал

def t_run_command(command: str, folder: str = "", new_window: bool = False, timeout: int = 120):
    cwd = resolve(folder) if folder else (current_project() or _workspace())
    if not Path(cwd).is_dir():
        return _res(f"нет папки {cwd}", False, f"⚠ Нет папки {cwd}\n")
    if new_window:
        # долгие команды (npm run dev, сервер) — в отдельном окне терминала, оно остаётся открытым
        subprocess.Popen(["powershell", "-NoExit", "-NoProfile", "-Command", command], cwd=str(cwd),
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
        return _res(f"запущено в новом окне терминала (папка {cwd}): {command}", True, f"🖥 {command}\n")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command], cwd=str(cwd),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=max(5, min(int(timeout or 120), 600)), stdin=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return _res(f"команда не завершилась за {timeout} с — если это сервер, запускай с new_window=true", False,
                    f"⏱ {command[:60]} — слишком долго\n")
    out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr.strip() else "")
    out = out[-8000:]
    ok = r.returncode == 0
    return _res(f"код выхода {r.returncode}, папка {cwd}\n{out}", ok,
                f"🖥 {command[:70]}" + (" ✔\n" if ok else f" — ошибка {r.returncode}\n"))


def risky_command(args: dict) -> bool:
    return bool(RISKY_CMD.search(str(args.get("command", ""))))


# ---------------------------------------------------------------- VS Code

def _code_env():
    return {k: v for k, v in os.environ.items()
            if k.upper() != "ELECTRON_RUN_AS_NODE" and not k.upper().startswith(("VSCODE_", "ELECTRON_"))}


def vscode_open(target: str, line: int = 0, new_window: bool = False) -> bool:
    import agent
    exe = agent.vscode_exe()
    if not exe:
        return False
    args = [exe, "-n" if new_window else "-r"]
    args += ["-g", f"{target}:{line}"] if line else [target]
    subprocess.Popen(args, env=_code_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def t_vscode_open(path: str, line: int = 0):
    p = resolve(path)
    if not p.exists():
        return _res(f"нет такого: {p}", False, f"⚠ Нет {p.name}\n")
    ok = vscode_open(str(p), int(line or 0), new_window=p.is_dir())
    return _res(f"открыто в VS Code: {p}" + (f", строка {line}" if line else ""), ok, f"💻 {p.name}\n")


def _vscode_window():
    import actions
    return actions.find_window(("code.exe", "cursor.exe"))


def t_vscode_command(command: str):
    """Любая команда VS Code через палитру команд (Ctrl+Shift+P): «Format Document», «Git: Commit»…"""
    import actions
    h = _vscode_window()
    if not h or not actions.focus(h):
        return _res("VS Code не открыт", False, "⚠ VS Code не открыт\n")
    actions.keys("ctrl", "shift", "p", pause=0.35)
    actions.paste_text(command)
    time.sleep(0.45)
    actions.keys("enter", pause=0.3)
    return _res(f"выполнена команда VS Code «{command}» (результат проверь через look_screen)", None,
                f"⌨ VS Code: {command}\n")


def t_vscode_state():
    import codehelp
    import context
    projs = context.vscode_projects()
    if not projs:
        return _res("VS Code не открыт", False, "⚠ VS Code не открыт\n")
    root = current_project()
    lines = [f"проект: {p['project']}, файл: {p['file'] or '—'}" + (" (не сохранён)" if p["unsaved"] else "") +
             (" — активное окно" if p["active"] else "") for p in projs]
    text = "\n".join(lines) + (f"\nпапка проекта: {root}" if root else "")
    ed = codehelp.editor_file()
    if ed:
        path = codehelp._find_file(ed[0], ed[1])
        if path:
            text += f"\n\nоткрытый файл {path}:\n" + codehelp.numbered(codehelp.read_file(path))[:MAX_READ]
    return _res(text, True, "💻 Посмотрел VS Code\n")


TEMPLATES = {"react": "react", "react-ts": "react-ts", "vue": "vue", "svelte": "svelte", "vanilla": "vanilla",
             "next": None, "python": None, "html": None}


def t_new_project(kind: str = "react", name: str = "", folder: str = ""):
    kind = (kind or "react").lower().replace("typescript", "ts").replace(" ", "-")
    kind = {"реакт": "react", "react+ts": "react-ts", "react-typescript": "react-ts", "next.js": "next", "nextjs": "next",
            "js": "vanilla", "javascript": "vanilla", "сайт": "html", "website": "html"}.get(kind, kind)
    name = re.sub(r"[^\w\-]", "-", (name or f"{kind}-app").strip().lower()).strip("-") or "app"
    base = resolve(folder) if folder else _workspace()
    base.mkdir(parents=True, exist_ok=True)
    dest = base / name
    if dest.exists() and any(dest.iterdir()):
        return _res(f"папка {dest} уже есть и не пустая — выбери другое имя", False, f"⚠ {name} уже есть\n")
    if kind in ("react", "react-ts", "vue", "svelte", "vanilla"):
        cmds = [f"npx --yes create-vite@latest {name} --template {TEMPLATES[kind]} --no-interactive",
                f"cd {name}; npm install"]
    elif kind == "next":
        cmds = [f"npx --yes create-next-app@latest {name} --ts --eslint --app --src-dir --use-npm --yes"]
    elif kind == "python":
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "main.py").write_text('def main():\n    print("Привет от Ultron!")\n\n\nif __name__ == "__main__":\n    main()\n',
                                      encoding="utf-8")
        (dest / "README.md").write_text(f"# {name}\n", encoding="utf-8")
        cmds = [f"cd {name}; python -m venv .venv"]
    else:
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "index.html").write_text(
            "<!doctype html>\n<html lang=\"ru\">\n<head>\n  <meta charset=\"utf-8\">\n  <meta name=\"viewport\" "
            "content=\"width=device-width, initial-scale=1\">\n  <title>" + name + "</title>\n  <link rel=\"stylesheet\" "
            "href=\"style.css\">\n</head>\n<body>\n  <h1>" + name + "</h1>\n  <script src=\"script.js\"></script>\n</body>\n</html>\n",
            encoding="utf-8")
        (dest / "style.css").write_text("body { font-family: system-ui, sans-serif; margin: 40px; }\n", encoding="utf-8")
        (dest / "script.js").write_text("console.log('ready');\n", encoding="utf-8")
        cmds = []
    log_out = []
    for c in cmds:
        r = t_run_command(c, str(base), timeout=420)
        log_out.append(r.text[-1500:])
        if r.ok is False:
            return _res(f"не получилось: {c}\n" + r.text[-3000:], False, f"⚠ Проект {name}: ошибка на «{c[:50]}»\n")
    vscode_open(str(dest), new_window=True)
    try:
        import planner
        planner.note_project(str(dest), "vscode")
    except Exception:
        pass
    run = "npm run dev" if kind in ("react", "react-ts", "vue", "svelte", "vanilla", "next") else ""
    return _res(f"проект {kind} создан: {dest}, открыт в VS Code." + (f" Запуск: {run} (run_command с new_window=true)." if run else ""),
                dest.exists(), f"⚛ Создал проект {name} ({kind}) — открыт в VS Code\n", {"path": str(dest)})


# ---------------------------------------------------------------- Zoom

def t_zoom(action: str = "start", meeting: str = "", password: str = ""):
    import actions
    a = (action or "start").lower()
    if a == "join" or meeting:
        m = re.search(r"/j/(\d+)", meeting or "")
        conf = m.group(1) if m else meeting
        pm = re.search(r"pwd=([\w.\-]+)", meeting or "")
        r = actions.zoom_join(conf, password or (pm.group(1) if pm else ""))
    else:
        r = actions.zoom_start()
    ok = not r.startswith("Не ")
    hint = "" if config.get("ZOOM_PMI") or a == "join" else \
        " Zoom открыт: чтобы начать конференцию, найди на экране кнопку «Новая конференция» (look_screen) и нажми её (click)."
    return _res(r + hint, ok, f"🎥 Zoom: {r}\n")


# ---------------------------------------------------------------- экран, мышь, клавиатура («сделай за меня»)

u32 = ctypes.windll.user32
_geo = {"scale": 1.0, "w": 0, "h": 0}


def t_look_screen(note: str = ""):
    """Снимок экрана — Claude видит картинку. Координаты для click — в пикселях ЭТОЙ картинки."""
    import base64
    import io

    from PIL import ImageGrab

    def grab():
        img = ImageGrab.grab(all_screens=False)
        w = min(1400, img.width)
        _geo.update(scale=img.width / w, w=w, h=round(img.height * w / img.width))
        img = img.resize((w, _geo["h"])) if w != img.width else img
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=80)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    import screen
    b64 = screen.hide_window_for(grab) if screen.hide_window_for else grab()
    return _res(f"снимок экрана {_geo['w']}×{_geo['h']} — координаты для click указывай в пикселях этого снимка",
                True, "👁 Посмотрел на экран\n", {"image": b64})


def _to_screen(x: float, y: float) -> tuple[int, int]:
    s = _geo["scale"] or 1.0
    return int(round(x * s)), int(round(y * s))


IRREVERSIBLE_RE = re.compile(r"(delete|удал|remove|merge|оплат|pay\b|purchase|buy|купить|перев[её]д|transfer|"
                             r"sign ?out|log ?out|выйти|reset|сброс|archive|архивир|force|уничтож|destroy)", re.I)


def click_risky(args: dict) -> bool:
    return bool(args.get("irreversible")) or bool(IRREVERSIBLE_RE.search(str(args.get("target") or "")))


def click_question(args: dict) -> str:
    what = str(args.get("target") or "").strip() or f"точку {args.get('x')},{args.get('y')}"
    return f"Нажать «{what}»? Это может быть необратимо. Скажи «да» или «нет»."


def t_click(x: int, y: int, button: str = "left", double: bool = False, target: str = "", irreversible: bool = False):
    if not _geo["w"]:
        return _res("сначала посмотри на экран (look_screen), чтобы знать координаты", False, "")
    import screen
    sx, sy = _to_screen(x, y)
    down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)

    def do():
        u32.SetCursorPos(sx, sy)
        time.sleep(0.05)
        for _ in range(2 if double else 1):
            u32.mouse_event(down, 0, 0, 0, 0)
            u32.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.08)
    # окно Ультрона на время клика убираем, чтобы попасть в то, что под ним
    screen.hide_window_for(do) if screen.hide_window_for else do()
    time.sleep(0.5)
    return _res(f"клик ({button}{', двойной' if double else ''}) в {x},{y} — проверь результат через look_screen",
                None, f"🖱 {target or 'Клик'} ({x},{y})\n")


def t_type_text(text: str, press_enter: bool = False):
    import actions
    actions.paste_text(text)
    if press_enter:
        time.sleep(0.1)
        actions.keys("enter")
    return _res(f"напечатано {len(text)} символов", None, f"⌨ Напечатал: {text[:40]}\n")


VK2 = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20,
       "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24,
       "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "`": 0xC0, "/": 0xBF, "\\": 0xDC, "-": 0xBD, "=": 0xBB,
       ",": 0xBC, ".": 0xBE, ";": 0xBA, "[": 0xDB, "]": 0xDD}


def t_press_keys(keys: str):
    """«ctrl+s», «ctrl+shift+`», «alt+tab», «f5», «enter»."""
    names = [k.strip().lower() for k in re.split(r"\s*\+\s*", keys or "") if k.strip()]
    codes = []
    for n in names:
        if n in VK2:
            codes.append(VK2[n])
        elif re.fullmatch(r"f([1-9]|1[0-2])", n):
            codes.append(0x70 + int(n[1:]) - 1)
        elif len(n) == 1 and n.isalnum():
            codes.append(ord(n.upper()))
        else:
            return _res(f"не знаю клавишу «{n}»", False, "")
    for c in codes:
        u32.keybd_event(c, 0, 0, 0)
        time.sleep(0.02)
    for c in reversed(codes):
        u32.keybd_event(c, 0, 2, 0)
    time.sleep(0.3)
    return _res(f"нажато {keys}", None, f"⌨ {keys}\n")


def t_scroll(amount: int = -3):
    u32.mouse_event(0x0800, 0, 0, int(amount) * 120, 0)
    time.sleep(0.2)
    return _res(f"прокрутка {amount}", None, "🖱 Прокрутка\n")


# ---------------------------------------------------------------- регистрация в tools.TOOLS

def register(Tool, TOOLS, S, I, B):
    add = [
        Tool("write_file", "files", "act", "Создать или перезаписать файл с содержимым content (любой путь: "
             "абсолютный, «Рабочий стол/x.txt», «~/…» или относительный — от проекта, открытого в VS Code). "
             "Старая версия сохраняется в резервную копию. open_in_vscode=true (по умолчанию) — сразу открыть в VS Code. "
             "append=true — дописать в конец.", {"path": S, "content": S, "open_in_vscode": B, "append": B},
             ["path", "content"], t_write_file),
        Tool("read_file", "files", "read", "Прочитать текстовый файл / код (до 40 тыс. символов).", {"path": S},
             ["path"], t_read_file),
        Tool("list_folder", "files", "read", "Что лежит в папке (пусто — папка текущего проекта).", {"path": S}, [],
             t_list_folder),
        Tool("make_folder", "files", "act", "Создать папку.", {"path": S}, ["path"], t_make_folder),
        Tool("move_file", "files", "act", "Переместить или переименовать файл/папку.", {"src": S, "dst": S},
             ["src", "dst"], t_move),
        Tool("delete_file", "files", "confirm", "Удалить файл или папку (в Корзину).", {"path": S}, ["path"], t_delete,
             ask=lambda a: f"Удалить «{a.get('path')}» в Корзину?"),
        Tool("run_command", "terminal", "act", "Выполнить команду PowerShell в папке folder (пусто — открытый проект): "
             "npm install, git status, python main.py, pip install … Вывод вернётся. Долгие (npm run dev, серверы) — "
             "new_window=true: откроется отдельный терминал.", {"command": S, "folder": S, "new_window": B, "timeout": I},
             ["command"], t_run_command, ask=lambda a: f"Выполнить команду «{a.get('command')}»? Её не отменить.",
             risky=risky_command),
        Tool("new_project", "vscode", "act", "Создать новый проект и открыть в VS Code: kind = react | react-ts | vue | "
             "svelte | vanilla | next | python | html; name — имя папки; folder — где (пусто — Документы/ULTRON). "
             "Для React — Vite, зависимости ставятся сами.", {"kind": S, "name": S, "folder": S}, ["kind"], t_new_project),
        Tool("vscode_open", "vscode", "act", "Открыть файл или папку в VS Code (line — перейти к строке).",
             {"path": S, "line": I}, ["path"], t_vscode_open),
        Tool("vscode_command", "vscode", "act", "Выполнить любую команду VS Code через палитру (Ctrl+Shift+P), "
             "по её английскому названию: «Format Document», «File: Save All», «Git: Commit», «Terminal: Create New "
             "Terminal», «Extensions: Install Extensions», «Developer: Reload Window»…", {"command": S}, ["command"],
             t_vscode_command),
        Tool("vscode_state", "vscode", "read", "Что открыто в VS Code: проект, его папка, активный файл и его код "
             "с номерами строк.", {}, [], t_vscode_state),
        Tool("zoom", "apps", "act", "Zoom: action = start (новая/личная конференция) | join (meeting — номер или "
             "ссылка, password — код).", {"action": S, "meeting": S, "password": S}, [], t_zoom),
        Tool("look_screen", "computer", "read", "Посмотреть на экран (снимок). Нужен перед click и чтобы проверить "
             "результат действий в окнах.", {"note": S}, [], t_look_screen),
        Tool("click", "computer", "act", "Клик мышью по точке x,y В ПИКСЕЛЯХ ПОСЛЕДНЕГО СНИМКА look_screen. "
             "button = left | right, double = двойной. target — что нажимаешь (текст кнопки/ссылки); "
             "irreversible=true — если клик необратим (удалить, оплатить, merge).",
             {"x": I, "y": I, "button": S, "double": B, "target": S, "irreversible": B}, ["x", "y"], t_click,
             ask=click_question, risky=click_risky),
        Tool("type_text", "computer", "act", "Напечатать текст в активное поле (press_enter — нажать Enter после).",
             {"text": S, "press_enter": B}, ["text"], t_type_text),
        Tool("press_keys", "computer", "act", "Нажать сочетание клавиш: «ctrl+s», «ctrl+shift+`», «alt+tab», «f5», "
             "«enter», «esc».", {"keys": S}, ["keys"], t_press_keys),
        Tool("scroll", "computer", "act", "Прокрутить колесом там, где курсор: amount < 0 — вниз, > 0 — вверх.",
             {"amount": I}, [], t_scroll),
    ]
    for t in add:
        TOOLS[t.name] = t
