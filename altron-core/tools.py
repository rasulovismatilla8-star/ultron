"""Инструменты Альтрона: единый реестр действий с разрешениями и проверкой результата.

Каждый инструмент принадлежит МОДУЛЮ (программы, файлы, интернет, звук…). У модуля своё разрешение
(настройка PERM_<МОДУЛЬ>): allow — делать сразу, ask — каждый раз спрашивать «да/нет», deny — запрещено
(инструмент даже не показывается нейросети). Инструменты уровня "confirm" (закрыть программу, отправить
сообщение, выключить ПК) спрашивают ВСЕГДА, независимо от настроек.

Новый инструмент = функция + запись в TOOLS. Ядро и цикл задач (tasks.py) менять не нужно.
У действия может быть проверка (verify): после выполнения она смотрит на ПК и честно сообщает,
получилось ли (окно появилось, громкость изменилась, процесс закрылся).
"""
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import config

log = logging.getLogger("altron.tools")

# модуль → (название, разрешение по умолчанию)
MODULES = {
    "system": ("Состояние ПК и рабочего пространства", "allow"),
    "apps": ("Программы и окна", "allow"),
    "files": ("Файлы и папки", "allow"),
    "web": ("Браузер и интернет", "allow"),
    "media": ("Звук и музыка", "allow"),
    "vscode": ("VS Code и проекты", "allow"),
    "reminders": ("Напоминания и таймеры", "allow"),
    "messages": ("Сообщения (Telegram, WhatsApp)", "allow"),
    "terminal": ("Терминал (команды PowerShell, npm, git)", "allow"),
    "computer": ("Управление экраном: видеть, кликать, печатать", "allow"),
    "power": ("Питание ПК", "ask"),
}
PERMISSIONS = ("allow", "ask", "deny")


def permission(module: str) -> str:
    v = (config.get(f"PERM_{module.upper()}") or MODULES.get(module, ("", "ask"))[1]).lower()
    return v if v in PERMISSIONS else "ask"


@dataclass
class Result:
    text: str                       # что увидит нейросеть
    ok: bool | None = None          # проверка: True — подтверждено, False — не получилось, None — не проверялось
    step: str = ""                  # строка для чата
    extra: dict = field(default_factory=dict)   # например {"files": [...]} для интерфейса


@dataclass
class Tool:
    name: str
    module: str
    level: str                      # read | act | confirm
    desc: str
    params: dict
    required: list
    fn: Callable
    ask: Callable | None = None     # текст вопроса для подтверждения: fn(args) -> str
    risky: Callable | None = None   # fn(args) -> True, если именно ЭТОТ вызов опасен (например, «del» в терминале)

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.desc,
            "parameters": {"type": "object", "properties": self.params, "required": self.required}}}

    def needs_confirm(self, args: dict | None = None) -> bool:
        if self.level == "confirm":
            return True
        if self.risky and self.risky(args or {}):
            return True
        return self.level == "act" and permission(self.module) == "ask"

    def allowed(self) -> bool:
        return permission(self.module) != "deny"


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}


# ---------------------------------------------------------------- вспомогательное

def _windows_now() -> list:
    import context
    return context.windows()


def _wait_for(pred, timeout: float = 7.0, step: float = 0.4):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = pred()
            if r:
                return r
        except Exception:
            pass
        time.sleep(step)
    return None


def _match_window(name: str, wins: list):
    n = name.lower().strip()
    import commands
    alias = commands.APP_NAMES.get(n, n)
    keys = {n, alias, n.translate(commands.TRANSLIT)}
    for w in wins:
        hay = (w["title"] + " " + w["app"] + " " + w["proc"]).lower()
        if any(k and len(k) >= 3 and k in hay for k in keys):
            return w
    return None


def _com():
    """Звук Windows — это COM: в каждом потоке его нужно инициализировать (задачи работают в отдельных потоках)."""
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass


def get_volume():
    """Текущая громкость 0–100 и mute (через pycaw), или None."""
    _com()
    try:
        from pycaw.pycaw import AudioUtilities
        ep = AudioUtilities.GetSpeakers().EndpointVolume
        return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
    except Exception:
        try:
            import comtypes
            from ctypes import POINTER, cast
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            dev = AudioUtilities.GetSpeakers()
            iface = dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
            ep = cast(iface, POINTER(IAudioEndpointVolume))
            return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
        except Exception as e:
            log.debug("volume read failed: %s", e)
            return None


def set_volume_exact(level: int) -> bool:
    _com()
    try:
        from pycaw.pycaw import AudioUtilities
        ep = AudioUtilities.GetSpeakers().EndpointVolume
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(max(0, min(100, level)) / 100, None)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- инструменты: система

def t_observe(include_processes: bool = False) -> Result:
    import context
    snap = context.snapshot(include_procs=bool(include_processes))
    return Result(context.snapshot_text(snap), True, "👁 Посмотрел, что открыто и как себя чувствует ПК\n")


# ---------------------------------------------------------------- программы и окна

def t_open_app(name: str) -> Result:
    import commands
    target = (name or "").strip()
    cmd = commands.resolve_target(target.lower())
    if not cmd:
        return Result(f"не знаю программу или сайт «{target}»", False, f"✖ Не нашёл программу «{target}»\n")
    before = {w["hwnd"] for w in _windows_now()}
    reply = commands.execute(cmd)
    label = cmd["args"].get("name") or target
    if cmd["action"] == "open_site":
        ok = bool(_wait_for(_browser_window, 6))
        return Result(f"{reply} {'(браузер открыт ✔)' if ok else '(окно браузера не увидел)'}", ok,
                      f"🌐 Открыл {label}" + (" ✔\n" if ok else " — браузер не появился ✖\n"))
    w = _wait_for(lambda: _match_window(target, _windows_now()) or
                  next((x for x in _windows_now() if x["hwnd"] not in before), None), 8)
    ok = bool(w)
    title = f" (окно «{w['title'][:60]}»)" if w else ""
    return Result(f"{reply}{title} {'— проверено ✔' if ok else '— окно за 8 секунд не появилось'}", ok,
                  f"🚀 Открыл {label}" + (" ✔\n" if ok else " — окна не видно ✖\n"))


def _browser_window():
    return next((x for x in _windows_now()
                 if x["proc"].lower() in ("chrome.exe", "msedge.exe", "firefox.exe", "browser.exe", "opera.exe")), None)


def t_close_app(name: str) -> Result:
    """Закрываем как крестиком (WM_CLOSE): программа успеет спросить «сохранить?». Не вышло — taskkill без /F."""
    import ctypes

    import commands
    wins = [w for w in _windows_now() if _match_window(name, [w])]
    if not wins and not commands._close(name):
        return Result(f"окна «{name}» среди открытых нет — закрывать нечего", False, f"⚠ {name} не открыт\n")
    for w in wins:
        ctypes.windll.user32.PostMessageW(w["hwnd"], 0x0010, 0, 0)     # WM_CLOSE
    gone = _wait_for(lambda: not _match_window(name, _windows_now()), 5)
    if not gone and wins:
        commands._close(name)
        gone = _wait_for(lambda: not _match_window(name, _windows_now()), 3)
    if gone:
        return Result(f"{name} закрыт ✔", True, f"✖ Закрыл {name} ✔\n")
    return Result(f"«{name}» всё ещё открыт — возможно, программа спрашивает о сохранении", False,
                  f"⚠ {name} не закрылся (ждёт ответа о сохранении?)\n")


def t_focus_window(name: str) -> Result:
    import actions
    w = _match_window(name, _windows_now())
    if not w:
        return Result(f"окна «{name}» нет среди открытых", False, f"⚠ Нет окна «{name}»\n")
    ok = actions.focus(w["hwnd"])
    return Result(f"переключился на «{w['title'][:60]}»" + (" ✔" if ok else " (Windows не дала перевести фокус)"),
                  ok, f"🪟 Переключился на {w['app']}" + (" ✔\n" if ok else " ✖\n"))


# ---------------------------------------------------------------- файлы

def t_find_files(query: str = "", kind: str = "", content: str = "", place: str = "") -> Result:
    import filesearch
    req = {"query": query or "", "content": content or "", "kind": kind or None,
           "place": place or None, "days": None, "open": False, "recent": not (query or content)}
    if req["kind"] not in (None, *filesearch.KINDS.keys(), "folder"):
        req["kind"] = None
    items = filesearch.search(req)
    if not items and (query or content):
        # мягче: без фильтров по типу и месту; слово «внутри» пробуем и как имя
        loose = dict(req, kind=None, place=None, query=query or content, content="")
        items = filesearch.search(loose) or (filesearch.search(dict(loose, query="", content=query)) if query else [])
    if not items and (query or content):
        # перевод и синонимы от модели («законы человеческой природы» → «Laws of Human Nature»)
        import asyncio

        import llm
        try:
            kw = asyncio.run(llm.file_keywords(f"найди файл {query or content}"))
        except Exception:
            kw = None
        for q in (kw or {}).get("name", []):
            items = filesearch.search(dict(req, kind=None, place=None, query=q, content=""))
            if items:
                break
    if not items:
        return Result("ничего не найдено — ни по имени, ни по содержимому", False,
                      f"🔎 Искал «{query or content or kind}» — не нашёл\n")
    filesearch.remember(items)
    pub = filesearch.public(items)
    lines = "\n".join(f"{p['n']}. {p['name']} — {p['where']} ({p['date']})" for p in pub)
    return Result("найдено (номер. имя — папка):\n" + lines, True,
                  f"🔎 Нашёл {len(items)}: " + ", ".join(p["name"] for p in pub[:3]) + ("…\n" if len(pub) > 3 else "\n"),
                  {"files": pub})


def _pick_file(number: int):
    import filesearch
    items = filesearch.last_items(3600)
    if not items or not 1 <= int(number) <= len(items):
        return None
    return items[int(number) - 1]


def t_open_file(number: int, in_folder: bool = False) -> Result:
    import filesearch
    r = _pick_file(number)
    if not r:
        return Result("нет файла с таким номером — сначала find_files", False, "⚠ Нет такого файла в списке\n")
    ok = filesearch.open_path(r["path"], bool(in_folder))
    stem = os.path.splitext(r["name"])[0].lower()[:20]
    seen = _wait_for(lambda: any(stem in w["title"].lower() for w in _windows_now()), 6) if ok and not in_folder else ok
    return Result(f"открыт «{r['name']}»" + (" ✔" if seen else " (окно с ним пока не видно)"), bool(seen) if ok else False,
                  ("📂 Показал в папке " if in_folder else "📄 Открыл ") + r["name"] + (" ✔\n" if ok else " ✖\n"))


# ---------------------------------------------------------------- интернет

def t_web_search(query: str) -> Result:
    import asyncio

    import websearch
    try:
        res = asyncio.run(websearch.search(query, pages=2))
    except RuntimeError:
        loop = asyncio.new_event_loop()
        res = loop.run_until_complete(websearch.search(query, pages=2))
        loop.close()
    if not res:
        return Result("поиск ничего не дал", False, f"🌐 Искал «{query}» — пусто\n")
    lines = [f"- {r['title']} ({r['url']}): {(r.get('text') or r.get('snippet') or '')[:400]}" for r in res[:3]]
    return Result("результаты:\n" + "\n".join(lines), True, f"🌐 Нашёл в интернете: {res[0]['title'][:60]}\n",
                  {"sources": [{"title": r["title"], "url": r["url"]} for r in res[:3]]})


def t_open_url(url: str) -> Result:
    import commands
    import webbrowser
    u = (url or "").strip()
    if not re.match(r"^https?://", u):
        cmd = commands.resolve_target(u.lower())
        if cmd and cmd["action"] == "open_site":
            u = cmd["args"]["url"]
        elif re.fullmatch(r"[\w.-]+\.[a-zа-я]{2,}(/\S*)?", u, re.I):
            u = "https://" + u
        else:
            return Result(f"не понял адрес «{url}»", False, f"⚠ Не понял адрес {url}\n")
    webbrowser.open(u)
    ok = bool(_wait_for(_browser_window, 6))
    return Result(f"открыл {u}" + (" ✔" if ok else ""), ok, f"🌐 Открыл {u[:70]}\n")


# ---------------------------------------------------------------- звук

def t_set_volume(level: int = -1, change: int = 0, mute: bool = False) -> Result:
    import commands
    before = get_volume()
    if mute:
        commands.execute({"action": "volume", "args": {"mute": True}})
    elif level is not None and int(level) >= 0:
        if not set_volume_exact(int(level)):
            commands.execute({"action": "volume", "args": {"set": int(level)}})
    elif change:
        cur = before[0] if before else 50
        if not set_volume_exact(cur + int(change)):
            commands.execute({"action": "volume", "args": {"delta": int(change)}})
    time.sleep(0.2)
    after = get_volume()
    if after is None:
        return Result("громкость изменена (проверить не удалось)", None, "🔊 Громкость изменена\n")
    vol, muted = after
    ok = (muted != before[1]) if mute and before else (vol != (before[0] if before else -1) or
                                                       (level is not None and int(level) >= 0 and vol == int(level)))
    return Result(f"громкость сейчас {vol}%" + (", звук выключен" if muted else ""), ok,
                  f"🔊 Громкость {vol}%" + (" (без звука)" if muted else "") + "\n")


def t_media(key: str) -> Result:
    import commands
    k = {"pause": "play", "play": "play", "next": "next", "prev": "prev", "previous": "prev"}.get((key or "").lower(), "play")
    commands.execute({"action": "media", "args": {"key": k}})
    return Result("готово", None, {"play": "⏯ Пауза/воспроизведение\n", "next": "⏭ Следующий трек\n",
                                   "prev": "⏮ Предыдущий трек\n"}[k])


def t_youtube(query: str) -> Result:
    import actions
    r = actions.youtube_play(query)
    return Result(r, None, f"▶ YouTube: {query}\n")


# ---------------------------------------------------------------- VS Code

def t_open_in_vscode(folder: str = "", number: int = 0) -> Result:
    import agent
    import filesearch
    path, alt = None, ""
    if number:
        r = _pick_file(number)
        path = r["path"] if r else None
    elif folder:
        p = Path(os.path.expandvars(folder)).expanduser()
        if p.exists():
            path = str(p)
        else:
            items = filesearch.search({"query": folder, "content": "", "kind": "folder", "place": None,
                                       "days": None, "open": False})
            path = items[0]["path"] if items else None
            if len(items) > 1:
                alt = f" (похожая папка есть ещё: {items[1]['path']})"
    if not path:
        return Result(f"не нашёл папку «{folder or number}»", False, f"⚠ Не нашёл проект «{folder}»\n")
    exe = agent.vscode_exe()
    if not exe:
        return Result("VS Code не установлен", False, "⚠ VS Code не найден\n")
    if agent._vscode_admin_window():
        return Result("VS Code запущен от администратора — Windows не даёт открыть в нём папку", False,
                      "⚠ VS Code запущен от администратора\n")
    env = {k: v for k, v in os.environ.items()
           if k.upper() != "ELECTRON_RUN_AS_NODE" and not k.upper().startswith(("VSCODE_", "ELECTRON_"))}
    subprocess.Popen([exe, path], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    name = Path(path).name.lower()
    ok = bool(_wait_for(lambda: any(w["proc"].lower() == "code.exe" and name in w["title"].lower()
                                    for w in _windows_now()), 10))
    try:
        import planner
        planner.note_project(path if Path(path).is_dir() else str(Path(path).parent), "vscode")
    except Exception:
        pass
    return Result(f"открыт в VS Code: {path}" + (" ✔" if ok else " (окно пока не видно)") + alt, ok,
                  f"💻 VS Code: {Path(path).name}" + (" ✔\n" if ok else "\n"))


# ---------------------------------------------------------------- напоминания

def t_remind(phrase: str) -> Result:
    import reminders
    item = reminders.add(phrase)
    if not item:
        return Result("не понял время напоминания", False, "⚠ Не понял, когда напомнить\n")
    return Result(reminders.describe(item), True, f"⏰ {reminders.describe(item)}\n")


# ---------------------------------------------------------------- сообщения и питание (всегда с подтверждением)

def t_send_message(app: str, to: str, text: str) -> Result:
    import actions
    r = actions.send_whatsapp(to, text) if "whats" in (app or "").lower() else actions.send_telegram(to, text)
    ok = not re.search(r"не (нашёл|получилось|смог)|ошибк", r, re.I)
    return Result(r, ok, f"✉ {r}\n")


def t_power(action: str) -> Result:
    import commands
    a = {"lock": "lock", "sleep": "sleep", "shutdown": "shutdown", "restart": "restart"}.get((action or "").lower())
    if not a:
        return Result("неизвестное действие питания", False, "")
    return Result(commands.execute({"action": a, "args": {}}), None, f"⏻ {a}\n")


def t_screenshot() -> Result:
    import actions
    r = actions.screenshot()
    return Result(r, None, f"📸 {r}\n")


# ---------------------------------------------------------------- реестр

TOOLS = {t.name: t for t in [
    Tool("observe", "system", "read", "Посмотреть рабочее пространство: открытые окна, активное окно, проект в "
         "VS Code, вкладки браузера, загрузка ПК, батарея. include_processes — ещё и самые тяжёлые программы.",
         {"include_processes": B}, [], t_observe),
    Tool("open_app", "apps", "act", "Открыть программу или сайт по названию (браузер, телеграм, vs code, ютуб, "
         "калькулятор, загрузки…).", {"name": S}, ["name"], t_open_app),
    Tool("close_app", "apps", "confirm", "Закрыть программу (несохранённое пропадёт).", {"name": S}, ["name"],
         t_close_app, ask=lambda a: f"Закрыть {a.get('name')}? Несохранённое пропадёт."),
    Tool("focus_window", "apps", "act", "Переключиться на окно, которое УЖЕ открыто (по названию программы или "
         "заголовку). Не используй, чтобы открыть проект или файл — для этого open_in_vscode / open_file.",
         {"name": S}, ["name"], t_focus_window),
    Tool("find_files", "files", "read", "Найти файлы/папки на ПК по примерному имени (query) и/или словам внутри "
         "(content). kind: folder|doc|word|excel|ppt|pdf|image|video|audio|code|archive. place: Desktop|Downloads|"
         "Documents. Результат — пронумерованный список.",
         {"query": S, "kind": S, "content": S, "place": S}, [], t_find_files),
    Tool("open_file", "files", "act", "Открыть файл из последнего списка find_files по номеру (обычно 1 — лучший). "
         "in_folder=true — только если собеседник просил «показать в папке».", {"number": I, "in_folder": B}, ["number"], t_open_file),
    Tool("web_search", "web", "read", "Найти информацию в интернете (с источниками).", {"query": S}, ["query"],
         t_web_search),
    Tool("open_url", "web", "act", "Открыть сайт или адрес в браузере.", {"url": S}, ["url"], t_open_url),
    Tool("set_volume", "media", "act", "Громкость: level 0–100, или change (+10/−10), или mute=true.",
         {"level": I, "change": I, "mute": B}, [], t_set_volume),
    Tool("media", "media", "act", "Музыка: key = play (пауза/продолжить) | next | prev.", {"key": S}, ["key"], t_media),
    Tool("youtube_play", "media", "act", "Найти и включить видео или песню на YouTube.", {"query": S}, ["query"],
         t_youtube),
    Tool("open_in_vscode", "vscode", "act", "Открыть проект в VS Code. Если назван проект («пиццерия», «ultron») — "
         "передай folder = его название, папка найдётся сама (можно и путь). Либо number — номер папки из find_files.", {"folder": S, "number": I}, [], t_open_in_vscode),
    Tool("remind", "reminders", "act", "Поставить напоминание или таймер, phrase как сказал бы человек: "
         "«через 10 минут проверить почту», «завтра в 9 созвон».", {"phrase": S}, ["phrase"], t_remind),
    Tool("screenshot", "files", "act", "Сделать скриншот экрана (сохраняется в Изображения).", {}, [], t_screenshot),
    Tool("send_message", "messages", "act", "Отправить сообщение: app telegram|whatsapp, to — имя контакта, text.",
         {"app": S, "to": S, "text": S}, ["to", "text"], t_send_message,
         ask=lambda a: f"Отправить {a.get('to')} в {'WhatsApp' if 'whats' in str(a.get('app', '')).lower() else 'Telegram'}: "
                       f"«{a.get('text')}»?"),
    Tool("power", "power", "confirm", "Питание ПК: action = lock | sleep | restart | shutdown.", {"action": S},
         ["action"], t_power, ask=lambda a: {"lock": "Заблокировать компьютер?", "sleep": "Отправить компьютер в сон?",
                                             "restart": "Перезагрузить компьютер?",
                                             "shutdown": "Выключить компьютер?"}.get(str(a.get("action")), "Выполнить?")),
]}


import pctools  # noqa: E402  (файлы, терминал, VS Code, Zoom, экран/мышь/клавиатура)

pctools.register(Tool, TOOLS, S, I, B)


def available() -> list:
    """Инструменты, которые сейчас разрешены (запрещённые нейросеть даже не видит)."""
    return [t for t in TOOLS.values() if t.allowed()]


def question(tool: Tool, args: dict) -> str:
    q = tool.ask(args) if tool.ask else f"Выполнить «{tool.desc.split('.')[0].lower()}» ({args})?"
    return q + " Скажи «да» или «нет»."


def run(name: str, args: dict) -> Result:
    """Выполнить инструмент (подтверждение уже получено вызывающим, если оно нужно)."""
    t = TOOLS.get(name)
    if not t:
        return Result(f"нет инструмента {name}", False, f"⚠ Неизвестный инструмент {name}\n")
    if not t.allowed():
        return Result(f"модуль «{MODULES[t.module][0]}» запрещён в настройках", False,
                      f"⛔ {MODULES[t.module][0]}: запрещено в настройках\n")
    clean = {k: v for k, v in (args or {}).items() if k in t.params}
    try:
        return t.fn(**clean)
    except TypeError as e:
        return Result(f"неверные параметры: {e}", False, f"⚠ {name}: неверные параметры\n")
    except Exception as e:
        log.exception("tool %s failed", name)
        return Result(f"ошибка: {e}", False, f"⚠ {name}: {str(e)[:100]}\n")
