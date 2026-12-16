"""«Руки» ALTRON: клавиатура, буфер обмена, окна, сообщения, Zoom, скриншоты, заметки.

Контакты для сообщений — файл %APPDATA%\\ALTRON\\contacts.json (создаётся с примером):
  {"дима": {"telegram": "dima_username", "phone": "+79991234567"}}
С username Telegram сообщение отправляется надёжно; без него ALTRON ищет человека по имени в Telegram.
"""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import logging
import os
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

import config

log = logging.getLogger("altron.actions")
u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

CONTACTS = config.DATA / "contacts.json"
NOTES = Path(os.getenv("USERPROFILE", "")) / "Documents" / "ALTRON заметки.txt"
SHOTS = Path(os.getenv("USERPROFILE", "")) / "Pictures" / "ALTRON скриншоты"

# окно, которое было активным до того, как появился ALTRON (туда печатаем текст)
last_foreground = 0

VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
      "v": 0x56, "c": 0x43, "a": 0x41, "d": 0x44, "f": 0x46, "k": 0x4B, "s": 0x53, "f4": 0x73, "up": 0x26}


# ---------------------------------------------------------------- клавиатура и буфер

def keys(*names, pause=0.05):
    """Нажать сочетание: keys("ctrl", "v")."""
    codes = [VK[n] for n in names]
    for c in codes:
        u32.keybd_event(c, 0, 0, 0)
        time.sleep(0.01)
    for c in reversed(codes):
        u32.keybd_event(c, 0, 2, 0)
    time.sleep(pause)


def set_clipboard(text: str):
    k32.GlobalAlloc.restype = wt.HGLOBAL
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wt.HGLOBAL]
    k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    data = text.encode("utf-16-le") + b"\0\0"
    for _ in range(10):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, len(data))
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(13, h)  # CF_UNICODETEXT
    finally:
        u32.CloseClipboard()


def paste_text(text: str):
    set_clipboard(text)
    time.sleep(0.05)
    keys("ctrl", "v")


# ---------------------------------------------------------------- окна

def remember_foreground():
    """Вызывается перед показом окна ALTRON."""
    global last_foreground
    h = u32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    u32.GetWindowTextW(h, buf, 256)
    pid = wt.DWORD()
    u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    # окна самого Ultron (панель, окошко в углу) не запоминаем — нужно окно, где ты работал
    if h and buf.value not in ("ALTRON", "ULTRON", "U.L.T.R.O.N.") and pid.value != os.getpid():
        last_foreground = h


def focus(hwnd) -> bool:
    if not hwnd:
        return False
    u32.ShowWindow(hwnd, 9 if u32.IsIconic(hwnd) else 5)
    # обход защиты Windows от «кражи фокуса»: короткое нажатие Alt
    u32.keybd_event(VK["alt"], 0, 0, 0)
    u32.SetForegroundWindow(hwnd)
    u32.keybd_event(VK["alt"], 0, 2, 0)
    time.sleep(0.25)
    return u32.GetForegroundWindow() == hwnd


def find_window(proc_names=(), title_part=""):
    import psutil
    found = []
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() in proc_names}

    def cb(h, _):
        if not u32.IsWindowVisible(h):
            return True
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(h, buf, 256)
        if buf.value and ((pid.value in pids) or (title_part and title_part.lower() in buf.value.lower())):
            found.append(h)
        return True

    u32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)(cb), 0)
    return found[0] if found else 0


def wait_window(proc_names=(), title_part="", timeout=12.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = find_window(proc_names, title_part)
        if h:
            return h
        time.sleep(0.4)
    return 0


# ---------------------------------------------------------------- контакты

def contacts() -> dict:
    if not CONTACTS.exists():
        CONTACTS.write_text(json.dumps({
            "_пример": {"telegram": "username_без_собачки", "phone": "+79991234567",
                        "комментарий": "замени на своих людей; имя пиши маленькими буквами"}
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        return {k.lower(): v for k, v in json.loads(CONTACTS.read_text(encoding="utf-8")).items()
                if not k.startswith("_")}
    except Exception:
        return {}


def find_contact(name: str):
    import difflib
    c = contacts()
    n = name.lower().strip()
    if n in c:
        return n, c[n]
    # «диме», «диму» → «дима»
    hit = difflib.get_close_matches(n, list(c), n=1, cutoff=0.6)
    return (hit[0], c[hit[0]]) if hit else (name, {})


def save_contact(name: str, field: str, value: str):
    data = json.loads(CONTACTS.read_text(encoding="utf-8")) if CONTACTS.exists() else {}
    data.setdefault(name.lower(), {})[field] = value
    CONTACTS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- сообщения

TG_PROCS = ("telegram.exe", "ayugram.exe", "64gram.exe")


def send_telegram(name: str, text: str) -> str:
    key, info = find_contact(name)
    username = (info.get("telegram") or "").lstrip("@")
    if username:
        os.startfile(f"tg://resolve?domain={urllib.parse.quote(username)}")
        h = wait_window(TG_PROCS)
        time.sleep(1.8)
        if not focus(h):
            return "Не смог открыть Telegram."
    else:
        os.startfile("tg://")
        h = wait_window(TG_PROCS)
        time.sleep(1.2)
        if not focus(h):
            return "Не смог открыть Telegram. Он установлен?"
        # поиск чата по имени: Esc → поле поиска, вводим имя, Enter открывает первый результат
        keys("esc"); keys("esc")
        time.sleep(0.3)
        paste_text(name)
        time.sleep(1.5)
        keys("enter")
        time.sleep(1.0)
    paste_text(text)
    time.sleep(0.2)
    keys("enter")
    log.info("telegram message to %s sent", key)
    return f"Отправил в Telegram: {key}." + ("" if username else
                                              " Я искал чат по имени — проверь, тому ли ушло. Надёжнее добавить его username в контакты.")


def send_whatsapp(name: str, text: str) -> str:
    key, info = find_contact(name)
    phone = re.sub(r"[^\d]", "", info.get("phone", ""))
    if not phone:
        return (f"Не знаю номер для «{name}». Добавь его в контакты: скажи «запомни номер {name} плюс семь …» "
                f"или впиши в файл contacts.json.")
    os.startfile(f"whatsapp://send?phone={phone}&text={urllib.parse.quote(text)}")
    time.sleep(4)
    h = find_window(("whatsapp.exe", "whatsapp.root.exe"), "WhatsApp")
    if h and focus(h):
        time.sleep(1.5)
        keys("enter")
        return f"Отправил в WhatsApp: {key}."
    # нет приложения — веб-версия в браузере
    os.startfile(f"https://web.whatsapp.com/send?phone={phone}&text={urllib.parse.quote(text)}")
    return f"Открыл WhatsApp Web с готовым сообщением для {key} — нажми «Отправить», если не уйдёт само."


# ---------------------------------------------------------------- Zoom

def zoom_join(conf: str, pwd: str = "") -> str:
    conf = re.sub(r"\D", "", conf)
    if len(conf) < 9:
        return "Не расслышал номер конференции. Скажи цифры ещё раз."
    url = f"zoommtg://zoom.us/join?action=join&confno={conf}" + (f"&pwd={urllib.parse.quote(pwd)}" if pwd else "")
    os.startfile(url)
    return f"Подключаюсь к конференции {conf}."


def zoom_start() -> str:
    pmi = re.sub(r"\D", "", config.get("ZOOM_PMI") or "")
    if pmi:
        os.startfile(f"zoommtg://zoom.us/start?confno={pmi}&zc=0")
        return "Запускаю твою конференцию в Zoom."
    os.startfile("zoommtg://")
    return ("Открыл Zoom — нажми «Новая конференция». Чтобы я запускал её сам, впиши номер "
            "личной конференции в .env: ZOOM_PMI=…")


# ---------------------------------------------------------------- прочее

def type_text(text: str) -> str:
    if last_foreground:
        focus(last_foreground)
    paste_text(text)
    return "Напечатал."


def screenshot() -> str:
    from PIL import ImageGrab
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"скриншот {dt.datetime.now():%Y-%m-%d %H-%M-%S}.png"
    ImageGrab.grab(all_screens=True).save(p)
    return "Скриншот сохранён в «Изображения → ALTRON скриншоты»."


def note(text: str) -> str:
    NOTES.parent.mkdir(parents=True, exist_ok=True)
    with open(NOTES, "a", encoding="utf-8") as f:
        f.write(f"[{dt.datetime.now():%d.%m.%Y %H:%M}] {text}\n")
    return "Записал в заметки."


def youtube_play(query: str) -> str:
    """Находит первое видео на YouTube и сразу его открывает."""
    import httpx
    try:
        r = httpx.get("https://www.youtube.com/results", params={"search_query": query},
                      headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ru"}, timeout=8)
        m = re.search(r'"videoId":"([\w-]{11})"', r.text)
        if m:
            os.startfile(f"https://www.youtube.com/watch?v={m.group(1)}")
            return f"Включаю: {query}."
    except Exception as e:
        log.warning("youtube search failed: %s", e)
    os.startfile("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
    return f"Открыл поиск на YouTube: {query}."


def hotkey(name: str) -> str:
    combos = {
        "minimize_all": (("win", "d"), "Свернул все окна."),
        "switch_window": (("alt", "tab"), "Переключил окно."),
        "copy": (("ctrl", "c"), "Скопировал."),
        "paste": (("ctrl", "v"), "Вставил."),
        "select_all": (("ctrl", "a"), "Выделил всё."),
        "snip": (("win", "shift", "s"), "Выдели область для скриншота."),
        "close_window": (("alt", "f4"), "Закрыл окно."),
    }
    combo, reply = combos[name]
    if name in ("copy", "paste", "select_all", "close_window") and last_foreground:
        focus(last_foreground)
    keys(*combo)
    return reply
