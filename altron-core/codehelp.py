"""Помощник программиста: «объясни этот код», «найди ошибку», «что делает файл server.py».

Откуда берём код (по порядку):
  1) файл, названный во фразе («объясни файл server.py»);
  2) выделенный текст в окне, где ты работал (Ultron нажимает Ctrl+C и потом возвращает буфер как был);
     в терминалах Ctrl+C не нажимаем — там он прерывает программу;
  3) файл, открытый сейчас в VS Code / Cursor (по заголовку окна);
  4) код в буфере обмена;
  5) если кода нигде нет — снимок экрана (Claude видит картинку).
Ответ: сначала 1–2 фразы голосом, затем подробности и исправленный код — на экране.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger("altron.codehelp")

HELP_RE = re.compile(
    r"(объясн\w*|разбер\w*|расскаж\w*|прокомментиру\w*|что\s+(?:делает|значит|тут|здесь|не\s+так)|как\s+работает|"
    r"почему\s+не\s+работает|найди\s+(?:ошибк\w*|баг\w*)|исправь|почини|проверь|оптимизируй|улучши|отревью\w*|ревью)"
    r".{0,40}?\b(код\w*|функци\w*|скрипт\w*|класс\w*|метод\w*|ошибк\w*|баг\w*|файл\w*|строк\w*|программ\w*|"
    r"регулярк\w*|запрос\w*|выделенн\w*|этот|это)\b"
    r"|\b(?:explain|review|debug|fix)\s+(?:this|the|my)\s+(?:code|function|file|script|error)\b"
    r"|помоги\s+(?:мне\s+)?с\s+код\w*",
    re.I)
VERB_RE = re.compile(r"объясн|разбер|расскаж|что\s+делает|как\s+работает|ошибк|баг|исправ|почин|провер|ревью|"
                     r"оптимиз|улучш|explain|review|debug|fix", re.I)
# «объясни файл server.py», «что делает app.py», «найди ошибку в hud.js»
FILE_RE = re.compile(r"([\w\-.]{1,60}\.(?:py|js|ts|tsx|jsx|html|css|json|java|kt|cs|cpp|c|h|hpp|go|rs|php|rb|"
                     r"swift|sql|sh|ps1|bat|yaml|yml|toml|md|vue|svelte|dart|lua|r|m))\b", re.I)
FIX_RE = re.compile(r"ошибк|баг|не\s+работает|исправ|почин|debug|fix|bug|почему", re.I)
REVIEW_RE = re.compile(r"провер|ревью|review|улучш|оптимиз", re.I)

TERMINALS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "mintty.exe",
             "wezterm-gui.exe", "alacritty.exe", "putty.exe", "openconsole.exe"}
EDITORS = {"code.exe", "cursor.exe", "windsurf.exe"}
MAX_CODE = 60_000          # ~15 тыс. токенов — с запасом хватит на большой файл

RULES = """РЕЖИМ ПОМОЩНИКА ПРОГРАММИСТА. Тебе показали код ({source}) и просят: {task}.
Отвечай так:
1) Первые 1–2 предложения — суть простыми словами: что делает этот код или в чём настоящая ошибка.
   Их скажут голосом: без кода, без скобок, точек в именах и спецсимволов.
2) Дальше — подробности для экрана, коротко и по делу, markdown: список ключевых мест
   (с именами функций в `обратных кавычках` и номерами строк, если они есть), подводные камни.
3) Если есть ошибка или просили исправить/улучшить — покажи исправленный фрагмент ОДНИМ блоком
   ```язык … ``` (только изменённое место с парой строк вокруг, не весь файл) и одной фразой — почему так.
Не выдумывай: если чего-то не видно (нет нужного файла, обрезано) — так и скажи. Отвечай по-русски."""


# ---------------------------------------------------------------- распознавание просьбы

def wants(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 400:
        return False
    if HELP_RE.search(t):
        return True
    # «что делает hud.js», «найди ошибку в app.py», «разбери main.py»
    return bool(FILE_RE.search(t) and VERB_RE.search(t))


def task_of(text: str) -> str:
    if FIX_RE.search(text):
        return "найти ошибку и показать, как исправить"
    if REVIEW_RE.search(text):
        return "проверить код и предложить улучшения"
    return "объяснить, что делает этот код"


# ---------------------------------------------------------------- буфер обмена (Windows)

u32 = ctypes.WinDLL("user32", use_last_error=True) if os.name == "nt" else None
k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


def clipboard_text() -> str:
    if not u32:
        return ""
    u32.GetClipboardData.restype = wt.HANDLE
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wt.HGLOBAL]
    k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    for _ in range(10):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        h = u32.GetClipboardData(13)          # CF_UNICODETEXT
        if not h:
            return ""
        p = k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def _proc_of(hwnd) -> tuple[str, int]:
    try:
        import psutil
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return (psutil.Process(pid.value).name() or "").lower(), pid.value
    except Exception:
        return "", 0


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def work_window():
    """Окно, где человек работал: текущее, а если сверху окно Ultron — то, что было до него."""
    import actions
    h = u32.GetForegroundWindow()
    name, pid = _proc_of(h)
    if not h or pid == os.getpid():
        h = getattr(actions, "last_foreground", 0) or 0
        name, pid = _proc_of(h) if h else ("", 0)
    if h and pid == os.getpid():
        return 0, ""
    return h, name


def grab_selection(hwnd, proc: str) -> str:
    """Выделенный текст через Ctrl+C. Буфер потом возвращаем как был. В терминалах не трогаем."""
    if not u32 or not hwnd or proc in TERMINALS:
        return ""
    import actions
    old = clipboard_text()
    seq = u32.GetClipboardSequenceNumber()
    try:
        if u32.GetForegroundWindow() != hwnd and not actions.focus(hwnd):
            return ""
        actions.keys("ctrl", "c", pause=0.02)
        deadline = time.time() + 0.6
        while time.time() < deadline and u32.GetClipboardSequenceNumber() == seq:
            time.sleep(0.03)
        if u32.GetClipboardSequenceNumber() == seq:
            return ""                                   # ничего не выделено — буфер не менялся
        got = clipboard_text()
    finally:
        try:
            if u32.GetClipboardSequenceNumber() != seq and old:   # картинку в буфере не затираем
                actions.set_clipboard(old)              # вернуть то, что человек копировал сам
        except Exception:
            pass
    # VS Code без выделения копирует целую строку (с переводом строки в конце) — это не выделение
    if proc in EDITORS and got.endswith("\n") and got.count("\n") == 1:
        return ""
    return got


def looks_like_code(s: str) -> bool:
    s = (s or "").strip()
    if len(s) < 12:
        return False
    marks = len(re.findall(r"[{}();=<>\[\]]|\bdef\b|\bclass\b|\bfunction\b|\breturn\b|\bimport\b|=>|::|\bconst\b|\bvar\b|\blet\b", s))
    lines = s.count("\n") + 1
    return marks >= max(2, lines // 3)


# ---------------------------------------------------------------- файлы

def _find_file(name: str, project: str = "") -> str | None:
    """Ищет файл по имени: сначала в открытых проектах и папке Ultron, потом по всему индексу."""
    import filesearch
    name = name.strip().strip("«»\"'")
    cands = []
    try:
        filesearch.INDEX.ensure(wait=3)
        low = name.lower()
        for nm, path, is_dir, mtime, size in filesearch.INDEX.snapshot():
            if not is_dir and os.path.basename(path).lower() == low:
                cands.append((path, mtime))
    except Exception as e:
        log.debug("index lookup failed: %s", e)
    if not cands:
        try:
            for path, rank, is_dir in filesearch.windows_search([name], False, None, str(Path.home()).replace("\\", "/"), 30):
                if not is_dir and os.path.basename(path).lower() == name.lower():
                    cands.append((path, os.path.getmtime(path)))
        except Exception:
            pass
    if not cands:
        return None
    proj = project.lower()
    # открытый проект важнее, затем — свежее изменённый, и не служебные копии (build, node_modules, venv)
    junk = re.compile(r"\\(build|dist|node_modules|venv|\.venv|site-packages|__pycache__|\.git)\\", re.I)
    cands.sort(key=lambda c: (not (proj and f"\\{proj}\\" in c[0].lower()), bool(junk.search(c[0])), -c[1]))
    return cands[0][0]


def read_file(path: str) -> str:
    import codecs
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_CODE + 1)
    except OSError:
        return ""
    if b"\0" in data[:4000]:
        return ""                                       # двоичный файл
    cut = len(data) > MAX_CODE
    data = data[:MAX_CODE]
    try:
        # final=False терпит букву, разрезанную на краю, но ловит настоящий не-UTF-8
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=False)
    except UnicodeDecodeError:
        text = data.decode("cp1251", "replace")
    return text + ("\n… (дальше обрезано)" if cut else "")


def numbered(code: str) -> str:
    lines = code.split("\n")
    if len(lines) < 8:
        return code
    w = len(str(len(lines)))
    return "\n".join(f"{i:>{w}}| {ln}" for i, ln in enumerate(lines, 1))


def editor_file() -> tuple[str, str] | None:
    """Файл, открытый в VS Code / Cursor (активное окно редактора), и его проект."""
    import context
    for p in sorted(context.vscode_projects(), key=lambda x: not x["active"]):
        if p["file"] and FILE_RE.fullmatch(p["file"]):
            return p["file"], p["project"]
    return None


def collect(text: str) -> dict:
    """Находит код для объяснения. Синхронно (Ctrl+C, чтение файлов) — вызывать в потоке.
    → {"code", "source", "lang", "path"} или {"code": ""} (тогда смотрим на экран)."""
    m = FILE_RE.search(text)
    if m:
        ed = editor_file()
        path = _find_file(m.group(1), ed[1] if ed else "")
        if path:
            return {"code": read_file(path), "source": f"файл {path}", "path": path}
        return {"code": "", "missing": m.group(1).strip()}
    if re.search(r"(на|с)\s+экран", text, re.I):
        return {"code": ""}                             # «объясни код на экране» — сразу снимок экрана
    hwnd, proc = work_window() if u32 else (0, "")
    sel = grab_selection(hwnd, proc) if hwnd else ""
    if sel.strip():
        where = _title(hwnd)
        return {"code": sel[:MAX_CODE], "source": f"выделенный фрагмент в окне «{where[:80]}»"}
    if proc in EDITORS:
        ed = editor_file()
        if ed:
            path = _find_file(ed[0], ed[1])
            if path:
                return {"code": read_file(path), "source": f"файл {path}, открытый в редакторе", "path": path}
    clip = clipboard_text()
    if looks_like_code(clip):
        return {"code": clip[:MAX_CODE], "source": "код из буфера обмена"}
    return {"code": ""}


def prompt(text: str, got: dict) -> tuple[str, str]:
    """(системные правила, сообщение с кодом)."""
    rules = RULES.format(source=got.get("source") or "снимок экрана", task=task_of(text))
    ext = Path(got.get("path") or "").suffix.lstrip(".")
    body = numbered(got["code"]) if got.get("path") else got["code"]
    msg = f"{text}\n\nКод ({got.get('source')}):\n```{ext}\n{body}\n```"
    return rules, msg
