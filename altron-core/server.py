"""altron-core — локальный сервер ULTRON (FastAPI).

Эндпоинты (все требуют токен, кроме статических файлов интерфейса /app):
  POST /chat       — разговор, ответ приходит потоком (NDJSON, строка за строкой)
  POST /command    — действие на ПК (кнопки телефона)
  POST /confirm    — подтверждение опасного действия («да»/«нет»)
  GET/POST /remind — список / создание напоминаний, DELETE /remind/{id}
  GET  /status     — состояние ПК и ALTRON
  GET  /tts        — озвучить текст (mp3), POST /stt — распознать речь
  GET  /events     — поток событий (напоминания и т.п.)
  GET/POST /settings, POST /tunnel, GET/DELETE /history

Токен передаётся заголовком «Authorization: Bearer <токен>»,
заголовком «X-Altron-Token» или параметром ?token=.
"""
import asyncio
import hmac
import json
import logging
import logging.handlers
import os
import platform
import random
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import commands  # noqa: E402
import llm  # noqa: E402
import memory  # noqa: E402
import reminders  # noqa: E402
import speech  # noqa: E402
import codehelp  # noqa: E402
import devflow  # noqa: E402
import agentroom  # noqa: E402
import brains  # noqa: E402
import news  # noqa: E402
import portfolio  # noqa: E402
import briefing  # noqa: E402
import mascot  # noqa: E402
import reader  # noqa: E402
import mathhelp
import bugbounty
import accsec
import vision
import translit  # noqa: E402
import publish  # noqa: E402
import tunnel  # noqa: E402
import websearch  # noqa: E402
import knowledge  # noqa: E402
import emotion  # noqa: E402
import repeat  # noqa: E402
import screen  # noqa: E402
import codecheck  # noqa: E402
import agent  # noqa: E402
import persona  # noqa: E402
import filesearch  # noqa: E402
import context  # noqa: E402
import tasks  # noqa: E402
import tools  # noqa: E402
import dashboard  # noqa: E402
import planner  # noqa: E402
import modes  # noqa: E402
import claude  # noqa: E402


def greeting(english=False) -> str:
    p = persona.current()
    if english:
        return p["greet_en"]
    import random
    options = [g for g in p["greet"] if g != _last_greet["text"]] or p["greet"]
    _last_greet["text"] = random.choice(options)      # не одно и то же «Слушаю.» каждый раз
    return _last_greet["text"]


_last_greet = {"text": ""}

from fastapi import FastAPI, File, HTTPException, Request, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

VERSION = "1.4.0"
STARTED = time.time()

# ---------------------------------------------------------------- логи

def setup_logging():
    root = logging.getLogger()
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(config.LOGS / "altron.log", maxBytes=2_000_000, backupCount=3,
                                              encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    if sys.stderr and sys.stderr.isatty():
        root.addHandler(logging.StreamHandler())


setup_logging()
log = logging.getLogger("altron.core")

# ---------------------------------------------------------------- связь с десктопом

# Десктоп-приложение (если запущено в том же процессе) кладёт сюда свои функции:
#   show() — показать окно; mic_pause(bool|None) -> bool; voice() -> dict; reminder(item)
hooks: dict = {}


class Bus:
    """Простая шина событий для /events (телефон получает напоминания)."""

    def __init__(self):
        self.subs: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def publish(self, evt: dict):
        if not self.loop:
            return
        for q in list(self.subs):
            self.loop.call_soon_threadsafe(q.put_nowait, evt)


bus = Bus()

# ---------------------------------------------------------------- приложение

app = FastAPI(title="ULTRON core", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                   allow_credentials=False)

PUBLIC_PREFIXES = ("/app",)
_fails: dict[str, list] = {}


def _token_from(request: Request) -> str:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.headers.get("x-altron-token") or request.query_params.get("token") or ""


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or path == "/" or path.startswith(PUBLIC_PREFIXES) or path == "/favicon.ico":
        resp = await call_next(request)
        if path.startswith("/app"):
            resp.headers["Cache-Control"] = "no-cache"  # после обновления окно сразу берёт новые файлы
        return resp
    ip = request.client.host if request.client else "?"
    if ip == "127.0.0.1" and request.headers.get("cf-connecting-ip"):
        ip = "cf:" + request.headers["cf-connecting-ip"]  # запрос пришёл через туннель Cloudflare
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < 60]
    if len(recent) >= 10:
        return JSONResponse({"error": "Слишком много неверных попыток. Подожди минуту."}, status_code=429)
    given = _token_from(request)
    if not given or not hmac.compare_digest(given.encode(), config.token().encode()):
        recent.append(now)
        _fails[ip] = recent
        log.warning("rejected request %s from %s", path, ip)
        return JSONResponse({"error": "Нет доступа: неверный токен."}, status_code=401)
    return await call_next(request)


# ---------------------------------------------------------------- вспомогательное

def _line(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


COMMANDISH = re.compile(r"^(откр[оы]\w*|запуст\w*|включ\w*|зайд\w*|зайти|перейд\w*|закр[оы]\w*|покаж\w*|"
                        r"open|launch|start|close|run)(\s|$)", re.I)
WANT_RE = re.compile(r"^(мне )?(нужен|нужна|нужно|хочу|давай|дай|покажи|запили|врубай|вруби)\b", re.I)
LIST_REM_RE = re.compile(r"(какие|покажи|список|мои)\s+(у меня\s+)?(напоминани|таймер)", re.I)
CANCEL_OFF_RE = re.compile(r"отмени\w*\s+(выключение|перезагрузку|завершение)", re.I)
CLEAR_MEM_RE = re.compile(r"^(забудь (все|всё|наш разговор)|очисти (память|историю))", re.I)
# долговременная память
REMEMBER_RE = re.compile(r"^(?:запомни|запиши в память|заруби себе на носу|remember)(?:,?\s*(?:что|это|that))?[\s,:]+(.{3,})", re.I)
RECALL_RE = re.compile(r"(что ты (обо|про) (мне|меня) (знаешь|помнишь)|что ты помнишь (обо|про) (мне|меня)|"
                       r"что ты запомнил|что ты знаешь обо мне|what do you (know|remember) about me)", re.I)
FORGET_ALL_RE = re.compile(r"^забудь (все|всё) (обо|про) (мне|меня)|^сотри (всю )?память обо мне", re.I)
FORGET_RE = re.compile(r"^(?:забудь|сотри из памяти|forget)(?:,?\s*(?:что|про|о|об|that))?[\s,:]+(.{3,})", re.I)

# Погода — прямой ответ из модуля (Open-Meteo), мгновенно, без мозга и веб-поиска
WEATHER_RE = re.compile(
    r"(кака\w+\s+(сейчас\s+)?погод|что\s+с\s+погод|погода\s+(сейчас|сегодня|на\s+улице|за\s+окном)|"
    r"^погода\b|сколько\s+(сейчас\s+)?(градус|тепл|холодн)|какая\s+температур|тепло\s+ли|холодно\s+ли|"
    r"what'?s\s+the\s+weather|how'?s\s+the\s+weather)", re.I)
# прогноз на завтра/дни — тоже из модуля
WEATHER_FCAST_RE = re.compile(r"(погод\w*\s+(на\s+)?(завтра|неделю|выходн|дн[еия])|какая\s+погода\s+будет|прогноз\s+погод)", re.I)


async def weather_reply(text: str) -> str:
    """Короткий человеческий ответ о погоде из dashboard.weather() (реальные данные, кеш 15 мин)."""
    d = await dashboard.weather()
    if not d:
        return "[concern] Не смог получить погоду — похоже, нет сети. Как появится, спроси ещё раз."
    city = d.get("city") or config.get("HOME_CITY") or "Ташкент"
    now = f"[calm] {city}: сейчас {d['temp']}°"
    if d.get("text"):
        now += f", {str(d['text']).lower()}"
    if abs((d.get("feels", d["temp"])) - d["temp"]) >= 2:
        now += f", ощущается как {d['feels']}°"
    now += f". Ветер {d['wind']} м/с, влажность {d['humidity']}%."
    if WEATHER_FCAST_RE.search(text):
        for day in d.get("days", []):
            if day.get("label") == "Завтра":
                tomo = f" Завтра {day['min']}…{day['max']}°"
                if day.get("text"):
                    tomo += f", {str(day['text']).lower()}"
                if day.get("rain"):
                    tomo += f", осадки {day['rain']}%"
                now += tomo + "."
                break
    return now

SWITCH_HELLO = {
    "ultron": "[amused] Альтрон снова здесь. Скучал?",
}


def persona_command(text: str):
    """Переключение персонажа и вопросы «кто говорит». Возвращает ответ или None."""
    t = commands.normalize(text)
    key = persona.switch_request(t)
    if key:
        if key == persona.current_key():
            return f"[amused] Так я и так здесь — {persona.get(key)['name']}."
        persona.set_current(key)
        log.info("persona -> %s", key)
        return SWITCH_HELLO[key]
    if persona.WHO_RE.search(t):
        return f"[calm] С тобой говорит {persona.current()['name']}. "
    return None


def memory_command(text: str):
    t = commands.normalize(text)
    if re.match(r"^запомни\s+(номер|телефон|телеграм|ник|юзернейм)\b", t):
        return None  # это контакты — их понимает модуль команд
    if RECALL_RE.search(t) and not memory.facts():
        return "[calm] Пока почти ничего. Расскажи о себе — я запомню."
    # если факты есть — «что ты обо мне знаешь» отвечает сам персонаж своими словами (память у него в промпте)
    if FORGET_ALL_RE.search(t):
        memory.forget_all()
        return "[cold] Готово. Всё, что я знал о тебе, стёрто."
    m = REMEMBER_RE.match(t)
    if m:
        fact = "Сам просил запомнить: " + m.group(1).strip()
        memory.remember(fact, source="user")
        return "[proud] Запомнил."
    m = FORGET_RE.match(t)
    if m and not CLEAR_MEM_RE.search(t):
        gone = memory.forget(m.group(1))
        return "[calm] Забыл." if gone else "[curious] Такого я о тебе и не помнил."
    return None


def _merge_results(lists: list, limit: int = 8) -> list:
    best = {}
    for items in lists:
        for r in items:
            if r["path"] not in best or r["score"] > best[r["path"]]["score"]:
                best[r["path"]] = r
    return sorted(best.values(), key=lambda r: (-r["score"], -r["mtime"]))[:limit]


def _files_memo(reply: str, items: list) -> str:
    """Что запомнить в истории: ответ + список (чтобы потом понимать «открой второй»)."""
    lines = [f"{i['n']}. {i['name']} — {i['where']}" for i in filesearch.public(items)]
    return reply + ("\n" + "\n".join(lines) if lines else "")


CAM_ON_RE = re.compile(r"(включи|запусти|активируй)\w*\s+(режим\s+)?(жест\w*|камер\w*|управлени\w* жест\w*)", re.I)
CAM_OFF_RE = re.compile(r"(выключи|отключи|останови|убери)\w*\s+(режим\s+)?(жест\w*|камер\w*)", re.I)
HUD_RE = re.compile(r"(открой|покажи|разверни)\w*\s+(свою\s+|мою\s+|главн\w+\s+)?(панель(?!\s+управлен)|дашборд|интерфейс|ядро)",
                    re.I)
COMPACT_RE = re.compile(r"(компактн\w+ (режим|окно|вид)|сверни (панель|интерфейс)|спрячь панель)", re.I)


MOUSE_ON_RE = re.compile(r"(включи|запусти|давай)\w*\s+(управлени\w*\s+)?(мыш\w*|курсор\w*)\s*(рук\w*|жест\w*)?|"
                         r"(управля\w+|рабо\w+)\s+(мыш\w*|курсор\w*|windows|виндоус\w*)\s+рук\w*|"
                         r"управлени\w*\s+(windows|виндоус\w*|компьютер\w*|мыш\w*)\s+рук\w*", re.I)
MOUSE_OFF_RE = re.compile(r"(выключи|отключи|останови|хватит)\w*\s+(управлени\w*\s+)?(мыш\w*|курсор\w*)", re.I)


def device_command(t: str):
    """Камера, режим жестов, мышь рукой, панель — выполняет приложение на ПК."""
    if MOUSE_OFF_RE.search(t):
        return "[calm] Управление рукой выключено." if _hook("device", "mouse", {"on": False}) is not None else None
    if MOUSE_ON_RE.search(t):
        if not config.get_bool("CAMERA_ALLOWED"):
            return "[calm] Камера запрещена в настройках — без неё управлять рукой не получится."
        if _hook("device", "mouse", {"on": True}) is None:
            return "Управлять Windows рукой можно только в приложении на ПК."
        return ("[calm] Палец — мышь. Щипок — клик, два щипка — двойной клик, щипок на месте — правая кнопка. "
                "Кулак на секунду — выход.")
    if CAM_ON_RE.search(t):
        if not config.get_bool("CAMERA_ALLOWED"):
            return ("[calm] Камера сейчас запрещена в настройках. Разреши её в «Настройки → Камера», "
                    "и я включу режим жестов.")
        d = _hook("device", "camera", {"on": True})
        if d is None:
            return "Камерой можно управлять только в приложении на ПК."
        cam = d.get("camera", {})
        if cam.get("state") == "missing":
            return ("[concern] Для режима жестов нужны библиотеки OpenCV и MediaPipe — их пока нет. "
                    "Скажи, и я подготовлю установку.")
        return "[calm] Камера включена, режим жестов активен. Открытая ладонь — меню, щипок — выбрать."
    if CAM_OFF_RE.search(t):
        _hook("device", "camera", {"on": False})
        return "[calm] Камера выключена."
    if COMPACT_RE.search(t):
        return "[calm] Компактный режим." if _hook("device", "compact", {}) is not None else None
    if HUD_RE.search(t):
        return "[calm] Открываю панель." if _hook("device", "hud", {}) is not None else None
    return None


_await_file = {"until": 0.0}     # Альтрон спросил «Какой файл ищем?» и ждёт ответ


async def file_command(text: str):
    """Поиск файлов: «найди файл …», «где лежит …», «открой второй». Возвращает (ответ, extra) или None."""
    pick = filesearch.pick_request(text)
    if pick:
        items = filesearch.last_items()
        if pick[0] == "bad":
            return f"В списке всего {len(items)} — номера {pick[1]} нет.", {}
        n, reveal = pick
        r = items[n - 1]
        ok = await asyncio.to_thread(filesearch.open_path, r["path"], reveal)
        if not ok:
            return f"Не получилось открыть «{r['name']}» — возможно, его переместили или удалили.", {}
        return (f"Показываю «{r['name']}» в папке." if reveal else f"Открываю «{r['name']}»."), {"action": "open_file"}

    req = filesearch.parse_request(text)
    t = commands.normalize(text)
    if not req and _await_file["until"] > time.time():
        # ответ на «Какой файл ищем?» — вся фраза и есть название (или слова из текста)
        _await_file["until"] = 0
        if re.fullmatch(r"(нет|не надо|отмена|отмени|никакой|забудь|ничего)\b.*", t):
            return "[calm] Хорошо, не ищу.", {}
        if not commands.parse(text):
            req = filesearch.parse_request("найди файл " + t)
    if not req:
        return None
    if not (req["query"] or req["content"] or req["kind"] or req["place"] or req.get("recent") or req.get("days")):
        _await_file["until"] = time.time() + 90
        return ("[curious] Какой файл ищем? Скажи хотя бы часть названия, слово из текста или где он примерно лежит."), {}
    if req["open"]:
        # «открой папку загрузки» — обычная команда; «открой документ про ielts» — поиск файла
        cmd = commands.parse(text)
        q = req["query"]
        if cmd and not req["content"] and (not q or q in commands.APPS or q in commands.SITES):
            return None
    # подсказку модели (перевод / синонимы) просим сразу, параллельно с поиском — не ждём её зря потом
    kw_task = asyncio.create_task(llm.file_keywords(text)) if (req["query"] or req["content"]) else None
    items = await asyncio.to_thread(filesearch.search, req)
    if kw_task and items and items[0]["score"] >= 0.7:
        kw_task.cancel()                     # нашлось уверенно — модель не нужна
        kw_task = None
    # точного совпадения нет — берём подсказку модели и ищем ещё раз
    if kw_task:
        try:
            kw = await kw_task
        except Exception as e:
            log.info("file keywords failed: %s", e)
            kw = None
        log.info("file keywords for %r: %s", text, kw)
        if kw:
            # слова «по содержимому» берём, только если человек сам спрашивал про текст внутри:
            # иначе общие слова («задание», «magic word») приводят случайные файлы
            alts = [dict(req, query=q, content="") for q in kw["name"]]
            if req["content"]:
                alts += [dict(req, query="", content=c) for c in kw["content"]]
            more = await asyncio.gather(*(asyncio.to_thread(filesearch.search, a) for a in alts))
            items = _merge_results([items] + [[dict(r, score=r["score"] * 0.95) for r in m] for m in more])
    if items and (req["query"] or req["content"]):
        best = max(r["score"] for r in items)
        items = [r for r in items if r["score"] >= best - 0.3]   # хвост из слабых совпадений не нужен
        if req.get("recent"):
            items.sort(key=lambda r: -r["mtime"])
    soft = ""
    if not items and req["kind"] in ("image", "video", "audio", "doc", "text", "code") and (req["query"] or req["content"]):
        items = await asyncio.to_thread(filesearch.search, dict(req, kind=None))
        if items:
            soft = f"Среди {filesearch.KIND_NAMES.get(req['kind'], 'таких файлов')} не нашёл, но есть похожее. "
    what = filesearch.describe(req)
    if not items:
        return (f"[concern] Не нашёл {what} на компьютере. Скажи по-другому: часть имени, слово из текста "
                f"или где он примерно лежит."), {}
    filesearch.remember(items)
    pub = filesearch.public(items)
    top = items[0]
    clear_winner = len(items) == 1 or (top["score"] >= 0.85 and top["score"] - items[1]["score"] >= 0.15)
    if req["open"] and clear_winner:
        ok = await asyncio.to_thread(filesearch.open_path, top["path"], False)
        reply = f"Открываю «{top['name']}»." if ok else f"Нашёл «{top['name']}», но открыть не вышло."
        return reply, {"files": pub[:1], "memo": _files_memo(reply, items[:1])}
    if len(items) == 1:
        place = pub[0]["where"]
        reply = f"[proud] {soft}Нашёл: «{top['name']}» — {place}. Скажи «открой его» или нажми на него."
    else:
        n = len(items)
        reply = (f"[proud] {soft}Нашёл {n} {filesearch.plural(n, 'вариант', 'варианта', 'вариантов')} — показал на экране. "
                 f"Скажи «открой второй» или нажми на нужный.")
    return reply, {"files": pub, "memo": _files_memo(reply, items)}


async def handle_command_text(text: str):
    """Пытается выполнить текст как команду. Возвращает (ответ, extra) или None."""
    t = commands.normalize(text)
    for fn in (persona_command, memory_command):
        r = fn(text)
        if r:
            return r, {}
    r = device_command(t)
    if r:
        return r, {"action": "device"}
    for fn in (planner.command, modes.settings_command):   # «добавь в план …», «для английского открывай …»
        r = fn(text)
        if r:
            return r, {"action": "plan"}
    ans = await asyncio.to_thread(context.answer, t)   # «что у меня открыто», «как там компьютер»
    if ans:
        return ans, {"action": "context"}
    got = await file_command(text)
    if got:
        return got
    if CANCEL_OFF_RE.search(t):
        return await asyncio.to_thread(commands.execute, {"action": "cancel_shutdown"}), {}
    if LIST_REM_RE.search(t):
        items = reminders.list_all()
        if not items:
            return "Напоминаний нет. Ты свободен.", {}
        return " ".join(reminders.describe(i) for i in items[:5]), {}
    if CLEAR_MEM_RE.search(t):
        memory.clear()
        return "[amused] Готово, разговор забыт. А то, что я знаю о тебе, осталось.", {}
    cmd = commands.parse(text)
    # ответ на «На какое время поставить будильник?» — просто время: «на 8 утра», «в 7:30»
    if not cmd and re.match(r"^(на|в|к|через|завтра)?\s*\d", t) and len(t.split()) <= 5:
        last = next((m["content"] for m in reversed(memory.get()["messages"]) if m["role"] == "assistant"), "")
        if last.startswith("На какое время поставить будильник"):
            cmd = commands.parse("будильник " + t)
    # «мне нужен ютуб», «хочу телегу», «давай браузер» — тоже команды, у любого персонажа
    want_try = len(t.split()) <= 6 and WANT_RE.search(t) is not None
    if not cmd and (COMMANDISH.search(t) or want_try):
        # команда не распознана дословно — пробуем понять её по смыслу
        ctx = " ".join(m["content"] for m in memory.get()["messages"][-4:])
        g = await llm.guess_command(t, ctx)
        log.info("guessed command for %r: %s", t, g)
        if g and g.get("action") == "open" and g.get("target"):
            cmd = commands.resolve_target(str(g["target"]).lower())
        elif g and g.get("action") == "close" and g.get("target"):
            cmd = {"action": "close_app", "args": {"name": str(g["target"]).lower()}}
    if not cmd:
        return None
    if cmd["action"] == "message_raw":
        g = await llm.guess_message(t)
        if not g:
            return "Не понял, кому и что написать. Скажи, например: «напиши Диме в телеграм, что я опаздываю».", {}
        cmd = {"action": "send_message", "args": {**g, "app_name": "WhatsApp" if g["app"] == "whatsapp" else "Telegram"}}
    if cmd["action"] == "alarm_ask":
        return "На какое время поставить будильник? Скажи, например: «будильник на 8 утра».", {}
    if cmd["action"] == "alarm_cancel":
        n = reminders.cancel_alarms()
        return ("Будильник отключён." if n == 1 else f"Отключил будильники: {n}.") if n else "Будильников и так нет.", {}
    if cmd["action"] == "alarm_list":
        al = reminders.alarms()
        return ("Будильники: " + ", ".join(reminders.when_text(i) for i in al[:5]) + "." if al
                else "Будильников нет."), {}
    if cmd["action"] == "remind":
        item = reminders.add(cmd["args"]["phrase"], alarm=bool(cmd["args"].get("alarm")))
        if not item:
            return "Не понял, когда напомнить. Скажи, например: «напомни через 10 минут проверить почту».", {}
        return reminders.describe(item), {"reminder": item}
    if cmd["action"] == "open_app" and "visual studio code" in (str(cmd["args"].get("cmd", "")) + " " +
                                                                 commands.APP_NAMES.get(cmd["args"].get("name", ""), "")).lower():
        res = await asyncio.to_thread(agent.t_open_in_vscode, ".")
        if res.startswith("открыто"):
            return "Открыл VS Code с моей папкой ULTRON. Говори, что создать, — файлы появятся прямо там.", {"action": "open_app"}
        if res.startswith("не получилось"):
            return res[0].upper() + res[1:] + ".", {"action": "open_app"}
    if cmd["action"] in commands.DANGEROUS:
        c = commands.request_confirm(cmd)
        return c["question"], {"confirm": c}
    reply = await asyncio.to_thread(commands.execute, cmd)
    if llm.is_english(text):
        reply = english_reply(cmd, reply)
    return reply, {"action": cmd["action"]}


def english_reply(cmd: dict, ru_reply: str) -> str:
    a, args = cmd["action"], cmd.get("args", {})
    if a in ("open_app", "open_site"):
        return "Searching." if "search" in str(args.get("url", "")) else f"Opening {args.get('name', 'it')}."
    if a == "volume":
        return "Louder." if args.get("delta", 0) > 0 else "Quieter." if args.get("delta") else "Done."
    if a == "media":
        return {"next": "Next track.", "prev": "Previous track."}.get(args.get("key"), "Done.")
    if a == "lock":
        return "Locking the screen."
    return "Done."


def _persona_meta() -> dict:
    return {"type": "persona", **persona.info()}


async def _task_lines(gen, text: str, t0: float, save_user: bool = True):
    """Поток событий многошаговой задачи → строки NDJSON (шаги видны в чате, голосом звучит только итог)."""
    steps, final, mood = [], [], None
    try:
        async for piece in gen:
            if isinstance(piece, dict):
                if "step" in piece:
                    steps.append(piece["step"])
                    yield _line({"type": "step", "text": piece["step"]})
                elif "status" in piece:
                    yield _line({"type": "status", "text": piece["status"]})
                elif "files" in piece:
                    yield _line({"type": "files", "items": piece["files"]})
                elif "confirm" in piece:
                    yield _line({"type": "confirm", **piece["confirm"]})
                else:
                    yield _line({"type": "meta", **piece})
                continue
            clean, m = emotion.clean(piece)
            mood = mood or m
            if m:
                yield _line({"type": "emotion", "emotion": m})
            final.append(clean)
            yield _line({"type": "delta", "text": ("\n" if steps else "") + clean})
    except Exception as e:
        log.exception("task failed")
        final.append(f" Сбой задачи: {str(e)[:120]}")
        yield _line({"type": "delta", "text": final[-1]})
    reply = "".join(final).strip()
    yield _line({"type": "done", "text": reply, "emotion": mood, "seconds": round(time.time() - t0, 2)})
    if save_user:
        memory.add("user", text)
    memory.add("assistant", ("".join(steps) + reply).strip(), emotion=mood, persona=persona.current_key())
    planner.log_task(text, reply, "Не получилось" not in reply and "Сбой" not in reply)


async def _mode_lines(kind: str, arg, text: str, t0: float):
    """Режимы и сценарии «я пришёл» / «начнём работу» → поток событий как у обычного ответа."""
    yield _line(_persona_meta())
    yield _line({"type": "meta", "brain": "mode"})
    ui = {}
    if kind == "custom":
        m = modes.custom().get(arg)
        if m:
            ui = {"mode": arg}
            bus.publish({"type": "mode", **ui})
            _hook("mode", ui)
            async for ln in _task_lines(tasks.run(m["steps"]), text, t0):
                yield ln
            return
        reply = "Такого режима нет."
    elif kind == "create":
        name, steps = arg
        modes.save_custom(name, steps)
        reply = f"[proud] Режим «{name}» создан. Скажи «включи режим {name.lower()}» — и я сделаю: {steps}."
    elif kind == "continue":
        await asyncio.to_thread(planner.note_vscode_titles)
        proj = planner.project_for("yesterday")
        if not proj:
            reply = "[curious] Я пока не помню, над каким проектом ты работал. Скажи название — открою и запомню."
        else:
            res = await asyncio.to_thread(tools.run, "open_in_vscode", {"folder": proj["path"]})
            yield _line({"type": "step", "text": res.step})
            when = time.strftime("%d.%m", time.localtime(proj["ts"]))
            reply = (f"[calm] Продолжаем «{proj['name']}» — последний раз ты открывал его {when}. Открыл в VS Code."
                     if res.ok is not False else f"[concern] Хотел открыть «{proj['name']}», но не вышло: {res.text}")
            if res.ok is not False:
                planner.note_project(proj["path"], "continue")
    else:
        res = await asyncio.to_thread(modes.run_builtin, arg)
        for s in res["steps"]:
            yield _line({"type": "step", "text": s if s.endswith("\n") else s + "\n"})
        reply, ui = res["reply"], res["ui"]
    if ui:
        bus.publish({"type": "mode", **ui})
        _hook("mode", ui)
    reply, mood = emotion.clean(reply)
    if mood:
        yield _line({"type": "emotion", "emotion": mood})
    yield _line({"type": "delta", "text": reply})
    yield _line({"type": "done", "text": reply, "emotion": mood, "mode": ui.get("mode"),
                 "seconds": round(time.time() - t0, 2)})
    memory.add("user", text)
    memory.add("assistant", reply, emotion=mood, persona=persona.current_key())
    planner.log_task(text, reply, True)


# Конец разговора: «всё, спасибо», «хватит», «стоп», «достаточно», «на этом всё», «пока».
# Фраза должна состоять ТОЛЬКО из таких слов: «спасибо, а теперь открой браузер» — это новая просьба.
_END_WORDS = (r"(?:всё|все|это всё|это все|на этом всё|на этом все|достаточно|хватит|стоп|отбой|пока|до свидания|"
              r"до встречи|спасибо|спасибо большое|большое спасибо|благодарю|спасибо тебе|окей|ок|ладно|хорошо|понятно|"
              r"всё понятно|все понятно|ясно|можешь отдыхать|отдыхай|свободен|больше ничего|ничего не надо|"
              r"thanks|thank you|that'?s all|stop|enough|bye|ok)")
END_RE = re.compile(rf"^(?:ну\s+)?{_END_WORDS}(?:[\s,.!]+{_END_WORDS})*$", re.I)
END_SILENT_RE = re.compile(r"^(хватит|стоп|отбой|stop|enough)(\s+(хватит|стоп))?$", re.I)
END_HAS_RE = re.compile(r"(спасибо|благодарю|хватит|стоп|достаточно|отбой|пока|до свидания|на этом всё|на этом все|"
                        r"больше ничего|ничего не надо|отдыха|thanks|thank you|that'?s all|enough|bye|stop)", re.I)


def end_reply(text: str):
    """Фраза завершает разговор? → текст короткого ответа ("" — молча) или None."""
    t = commands.normalize(text).replace("ё", "е") if text else ""
    t = re.sub(r"[,.!?]+", " ", t).strip()
    t = re.sub(r"\s+", " ", t)
    if not t or not END_RE.match(t) or not END_HAS_RE.search(t):
        return None                                  # «окей», «ладно», «понятно» сами по себе — не прощание
    if END_SILENT_RE.match(t):
        return ""
    if re.search(r"(пока|до свидания|до встречи|bye)", t):
        return random.choice(["До встречи.", "Пока. Я рядом, если что.", "До связи."])
    if llm.is_english(text):
        return random.choice(["You're welcome.", "Anytime.", "Glad to help."])
    return random.choice(["Обращайся.", "Хорошо, я рядом.", "Пожалуйста.", "Всегда рад помочь.", "Понял, отдыхаю."])


async def chat_stream(text: str, confirm_id: str | None, source: str):
    text = translit.to_ru((text or "").strip())
    t0 = time.time()
    if not confirm_id and len(text) <= 24 and (commands.YES_RE.search(text) or commands.NO_RE.search(text)):
        confirm_id = tasks.latest_pending() or commands.latest_pending()   # «да» текстом вместо кнопки
    if confirm_id and tasks.has(confirm_id):
        # ответ «да/нет» на опасный шаг многошаговой задачи — продолжаем её с того же места
        async for ln in _task_lines(tasks.resume(confirm_id, text), text, t0, save_user=False):
            yield ln
        return
    if confirm_id:
        ok, reply = await asyncio.to_thread(commands.confirm, confirm_id, text)
        yield _line({"type": "meta", "brain": "command"})
        yield _line({"type": "delta", "text": reply})
        yield _line({"type": "done", "text": reply, "executed": ok})
        return
    # обратились по имени: «Альтрон, …» — убираем имя из фразы
    who = persona.called(text)
    if who:
        if who != persona.current_key():
            persona.set_current(who)
            log.info("persona -> %s (called by name)", who)
        text = persona.strip_call(text)
    yield _line(_persona_meta())
    if not commands.normalize(text):
        reply = greeting(llm.is_english(text))
        yield _line({"type": "meta", "brain": "command"})
        yield _line({"type": "delta", "text": reply})
        yield _line({"type": "done", "text": reply})
        return
    bye = end_reply(text)
    if bye is not None:
        # «всё, спасибо» / «хватит» — разговор окончен: голосовой модуль перестаёт дослушивать продолжение
        yield _line({"type": "meta", "brain": "command"})
        if bye:
            yield _line({"type": "delta", "text": bye})
        yield _line({"type": "done", "text": bye, "end": True})
        memory.add("user", text)
        if bye:
            memory.add("assistant", bye, persona=persona.current_key())
        return
    # «давай программировать» → VS Code + расширения + «какую папку?»; «создаём видео» → Claude Desktop
    flow = None
    if devflow.pending():
        flow = await asyncio.to_thread(devflow.answer, text)
    if flow is None and brains.wants_switch(text):
        flow = await brains.voice_switch(text)          # «переключи мозг на Sonnet / на Гемму»
    if flow is None and agentroom.pending() and not agentroom.wants(text):
        flow, started = agentroom.answer(text)          # ответы на вопросы креатора → команда начинает работу
        if started:
            bus.publish({"type": "room", "started": True, "task": text})
    if flow is None and (mu := re.search(r"https?://[^\s<>\"']+", text)) and \
            re.search(r"\b(открой|открыть|зайди|перейди|запусти|покажи|open|go to)\b", text, re.I):
        import webbrowser
        await asyncio.to_thread(webbrowser.open, mu.group(0).rstrip(".,)"))
        flow = "[calm] Открыл."
    if flow is None and (WEATHER_RE.search(text) or WEATHER_FCAST_RE.search(text)):
        flow = await weather_reply(text)                # «какая погода» — прямой ответ из модуля, без мозга/поиска
    if flow is None and not mathhelp.mode_on() and (qm := mathhelp.quick(text)):
        flow = f"[neutral] {qm}."                        # «сколько будет 15% от 2400» → «360» мгновенно, без лекции
    if flow is None and briefing.wants(text):
        flow = await briefing.morning()                 # «доброе утро» — погода, план, новости, лимит
    if flow is None and mascot.wants(text) and hooks.get("mascot"):
        threading.Thread(target=hooks["mascot"], daemon=True).start()   # робот-помощник летит смотреть экран
        flow = "[calm] Отправляю робота — сейчас посмотрит, что у тебя на экране."
    if flow is None and publish.wants_login(text):
        flow = "[calm] " + await asyncio.to_thread(publish.login)
    if flow is None and publish.wants(text):
        proj = portfolio.find(text)
        if proj is None and re.search(r"(последн|прошл|этот|эту|его|её)\w*\s+(проект|игр|сайт)", text, re.I):
            j = agentroom.state().get("job") or {}
            proj = Path(j["folder"]) if j.get("folder") and Path(j["folder"]).is_dir() else None
        if proj is None:
            flow = "[calm] Не понял, какой проект опубликовать. Скажи, например: «опубликуй змейку»."
        else:
            ok, msg = publish.start(proj, publish.target_of(text))
            flow = ("[joy] " if ok else "[calm] ") + msg
    if flow is None and (ncat := news.wants(text)):
        flow = await news.say(ncat)                     # «какие новости футбола / Узбекистана / в IT»
    if flow is None and agentroom.ready() and (proj := agentroom.wants_improve(text)):
        # «доработай змейку: добавь уровни» — команда дорабатывает существующий проект (с резервной копией)
        if agentroom.busy():
            flow = "[calm] Команда ещё занята прошлой задачей. Как закончат — возьмутся за доработку."
        elif agentroom.start(text, "", str(proj)):
            bus.publish({"type": "room", "started": True, "task": text})
            q = await agentroom.quota()
            flow = (f"[proud] Беру проект {proj.name} на доработку. Резервную копию сделал. Ход работы — во "
                    "вкладке Agent Room, итог скажу сам." +
                    (f" Внимание: бесплатных запросов осталось {q['remaining']} — может не хватить." if q and q["remaining"] < 12 else ""))
    if flow is None and devflow.wants_video(text):
        flow = await asyncio.to_thread(devflow.start_video)
    if flow is None and devflow.wants_code(text):
        flow = await asyncio.to_thread(devflow.start_coding)
    if flow is None and agentroom.wants(text):
        # тяжёлая задача → команда агентов (OpenRouter) работает в фоне, итог Ультрон скажет сам
        if not agentroom.ready():
            if re.search(r"agent\s*room|агент", text, re.I):
                flow = "[concern] Команда агентов не подключена: добавьте ключ OpenRouter в настройках, вкладка Agent Room."
        elif agentroom.busy():
            flow = "[calm] Команда ещё занята прошлой задачей. Как закончат — сообщу."
        elif agentroom.asks():
            # сначала уточняем: креатор задаёт 2-4 вопроса, команда стартует после ответа
            yield _line({"type": "status", "text": "Креатор читает задачу и готовит вопросы…"})
            qs = await agentroom.interview(text)
            bus.publish({"type": "room", "questions": qs, "task": text})
            q = await agentroom.quota()
            flow = ("[curious] Беру. Чтобы вышло по-настоящему красиво, пара вопросов от креатора. " +
                    " ".join(qs) + " Можно ответить коротко — или сказать «на твой вкус»." +
                    (f" И предупреждаю: бесплатных запросов на сегодня осталось {q['remaining']}, а на проект "
                     "нужно примерно десять." if q and q["remaining"] < 12 else ""))
        elif agentroom.start(text):
            bus.publish({"type": "room", "started": True, "task": text})
            flow = ("[proud] Собираю команду: креатор разобьёт задачу, ресерчер поищет нужное, кодер напишет, "
                    "тестер проверит, аналитик подведёт итог. Ход работы — во вкладке Agent Room, итог скажу сам.")
    if flow:
        reply, mood = emotion.clean(flow)
        yield _line({"type": "meta", "brain": "command"})
        if mood:
            yield _line({"type": "emotion", "emotion": mood})
        yield _line({"type": "delta", "text": reply})
        yield _line({"type": "done", "text": reply, "emotion": mood, "seconds": round(time.time() - t0, 2)})
        memory.add("user", text)
        memory.add("assistant", reply, emotion=mood, persona=persona.current_key())
        return
    # «перескажи эту страницу», «прочитай вслух» — чтение с экрана; «реши уравнение…», режим репетитора — математика
    pre_gen = None
    if sys.platform == "win32" and reader.wants(text):
        pre_gen = reader.stream(text)
    elif mathhelp.wants(text):
        pre_gen = mathhelp.stream(text)
    elif bugbounty.wants(text):
        pre_gen = bugbounty.stream(text)             # наставник по багбаунти: учёба, отчёты, журнал находок
    elif accsec.wants(text):
        pre_gen = accsec.stream(text)                # проверка безопасности СВОИХ аккаунтов (легально)
    mode = None if pre_gen else modes.detect(text)
    if mode:
        # «я пришёл», «давай начнём работу», «включи режим кино», «создай режим …», «продолжим вчерашний проект»
        async for ln in _mode_lines(mode[0], mode[1], text, t0):
            yield ln
        return
    if not pre_gen and sys.platform == "win32" and (ap := tasks.wants_autopilot(text)):
        # «автопилот: создай репозиторий на GitHub» — Ультрон сам работает мышью и клавиатурой, робот в углу
        async for ln in _task_lines(tasks.run(ap, autopilot=True), text, t0):
            yield ln
        return
    if not pre_gen and (tasks.wants_pc(text) or
                        (tasks.wants_task(text) and not (agent.wants_agent(text) and agent.wants_code_work(text)))):
        # цель из нескольких шагов: OBSERVE → PLAN → EXECUTE → VERIFY → REPORT
        async for ln in _task_lines(tasks.run(text), text, t0):
            yield ln
        return
    if not pre_gen and agent.wants_agent(text):
        # агент-программист: сам пишет файлы в папке ULTRON, по команде запускает и исправляет
        steps, final = [], []
        try:
            async for piece in agent.run(text):
                if isinstance(piece, dict):
                    if "step" in piece:
                        steps.append(piece["step"])
                        yield _line({"type": "step", "text": piece["step"]})
                    elif "status" in piece:
                        yield _line({"type": "status", "text": piece["status"]})
                    else:
                        yield _line({"type": "meta", **piece})
                    continue
                final.append(piece)
                yield _line({"type": "delta", "text": piece})
        except Exception as e:
            log.exception("agent failed")
            final.append(f" Сбой агента: {str(e)[:120]}")
            yield _line({"type": "delta", "text": final[-1]})
        reply = ("".join(steps) + "".join(final)).strip()
        yield _line({"type": "done", "text": reply, "seconds": round(time.time() - t0, 2)})
        memory.add("user", text)
        memory.add("assistant", reply, persona=persona.current_key())
        return
    code_help = False if pre_gen else codehelp.wants(text)   # «найди ошибку в app.py» — это про код, а не поиск файла
    try:
        got = None if (code_help or pre_gen) else await handle_command_text(text)
    except Exception as e:
        log.exception("command failed")
        got = (f"Команда не удалась: {e}", {})
    if got:
        reply, extra = got
        reply, mood = emotion.clean(reply)
        yield _line(_persona_meta())  # команда могла сменить персонажа
        yield _line({"type": "meta", "brain": "command"})
        if mood:
            yield _line({"type": "emotion", "emotion": mood})
        if extra.get("confirm"):
            yield _line({"type": "confirm", **extra["confirm"]})
        yield _line({"type": "delta", "text": reply})
        if extra.get("files"):
            yield _line({"type": "files", "items": extra["files"]})
        yield _line({"type": "done", "text": reply, "emotion": mood,
                     **{k: v for k, v in extra.items() if k not in ("confirm", "files", "memo")}})
        memory.add("user", text)
        memo = emotion.clean(extra["memo"])[0] if extra.get("memo") else reply
        memory.add("assistant", memo, emotion=mood, persona=persona.current_key())
        return

    full = []
    # облачный мозг ищет в интернете сам, посреди ответа — отдельный «поиск по запросу» ему не нужен
    query = None if claude.native_web() else websearch.query_from(commands.normalize(text) or text)
    if pre_gen:
        query = None
        gen = pre_gen
    screen_q = False
    if pre_gen:
        pass
    elif screen.wants_screen(text) and sys.platform == "win32" and not code_help:
        query = None
        screen_q = True
        try:
            img = screen.recent() or await asyncio.to_thread(screen.capture)   # снимок по горячей клавише или сейчас
            screen.forget()
            gen = llm.stream_screen(text, img)                # зрение — снимок экрана
        except Exception as e:
            log.warning("screen capture failed: %s", e)
            gen = llm.stream_reply(text)
    elif query:
        gen = llm.stream_web_answer(text, query)          # свежие данные — из интернета
    elif code_help:
        gen = llm.stream_codehelp(text)                   # «объясни этот код» — код из файла / выделения / экрана
    elif knowledge.is_code_question(text):
        gen = llm.stream_code(text)                       # программирование — документация DevDocs + код
    elif knowledge.is_knowledge_question(text) and not claude.active():
        gen = llm.stream_knowledge(text)                  # знания — из офлайн-Википедии
    else:
        gen = llm.stream_reply(text)
        head, ended = [], False
        async for piece in gen:                         # подсматриваем начало ответа
            head.append(piece)
            raw = "".join(x for x in head if isinstance(x, str))
            if len(raw) >= 40 or "\n" in raw:
                break
        else:
            ended = True
        raw = "".join(x for x in head if isinstance(x, str))
        m = re.match(r"^\s*(?:\[\w+\]\s*)?\[do\]\s*(.*)", raw, re.I | re.S)
        if m:
            rest = [raw]
            if not ended:
                async for piece in gen:
                    if isinstance(piece, str):
                        rest.append(piece)
            cmd = re.match(r"^\s*(?:\[\w+\]\s*)?\[do\]\s*(.*)", "".join(rest), re.I | re.S).group(1)
            cmd = re.sub(r"\[\w+\]", "", cmd.strip().splitlines()[0] if cmd.strip() else "").strip() or text
            log.info("chat -> action: %r -> %r", text, cmd)
            yield _line({"type": "status", "text": "Делаю: " + cmd})
            async for ln in _task_lines(tasks.run(f"{cmd}\n(Собеседник сказал дословно: «{text}»)"), text, t0):
                yield ln
            return

        async def _replay(first, more, done):
            for x in first:
                yield x
            if not done:
                async for x in more:
                    yield x
        gen = _replay(head, gen, ended)
    filt = emotion.Filter()
    recent = [m["content"] for m in memory.get()["messages"] if m["role"] == "assistant"][-8:]
    recent += [emotion.clean(a)[0] for _q, a in persona.current().get("examples", [])]   # примеры из промпта — не копировать
    guard = repeat.Guard(recent)    # не даём слово в слово повторять недавние фразы

    def emit(items, final=False):
        for it in items:
            if isinstance(it, dict):
                yield _line({"type": "emotion", **it})
            else:
                ok = guard.feed(it)
                if ok:
                    full.append(ok)
                    yield _line({"type": "delta", "text": ok})
        if final:
            ok = guard.flush()
            if ok:
                full.append(ok)
                yield _line({"type": "delta", "text": ok})

    try:
        async for piece in gen:
            if isinstance(piece, dict):
                if "status" in piece:
                    yield _line({"type": "status", "text": piece["status"]})
                else:
                    yield _line({"type": "meta", **piece})
                continue
            for ln in emit(filt.feed(piece)):
                yield ln
        for ln in emit(filt.flush(), final=True):
            yield ln
        if guard.mostly_repeated() and not query:
            # ответ почти целиком повторил старый — просим переписать заново, другими словами
            log.info("reply repeated old answers (%d dropped) — regenerating", guard.dropped)
            guard.dropped = guard.kept = 0
            filt = emotion.Filter()
            async for piece in llm.stream_reply(text, retry_note=True):
                if isinstance(piece, dict):
                    continue
                for ln in emit(filt.feed(piece)):
                    yield ln
            for ln in emit(filt.flush(), final=True):
                yield ln
    except Exception as e:
        log.exception("llm failed")
        msg = f" Сбой мозга: {str(e)[:120]}"
        full.append(msg)
        yield _line({"type": "delta", "text": msg})
    reply = "".join(full).strip()
    if screen_q and reply:
        vision.note_analysis(reply)                  # Vision запоминает последний разбор экрана
    fixed = False
    if "```" in reply:
        # проверяем код без запуска: дописываем забытые import, предупреждаем о синтаксических ошибках
        reply, warns, fixed = codecheck.fix_reply(reply)
        for w in dict.fromkeys(warns):
            note = f"\n\n⚠ Похоже, {w}. Скажи «исправь код» — поправлю."
            reply += note
            yield _line({"type": "delta", "text": note})
            fixed = True
    yield _line({"type": "done", "text": reply, "emotion": filt.first, "fixed": fixed,
                 "seconds": round(time.time() - t0, 2)})
    if reply:
        prev = next((m["content"] for m in reversed(memory.get()["messages"]) if m["role"] == "assistant"), "")
        memory.add("user", text)
        memory.add("assistant", reply, emotion=filt.first, persona=persona.current_key())
        asyncio.create_task(llm.extract_facts(text, prev))   # запоминаем факты о собеседнике
        if memory.needs_compress():
            asyncio.create_task(llm.compress_memory())


# ---------------------------------------------------------------- эндпоинты

@app.get("/")
async def root():
    return RedirectResponse("/app/")


@app.post("/chat")
async def chat(request: Request):
    body = await request.json()
    return StreamingResponse(chat_stream(body.get("text", ""), body.get("confirm_id"), body.get("source", "text")),
                             media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


SAFE_ACTIONS = {"open_app", "open_site", "volume", "media", "lock", "cancel_shutdown"}
QUICK = {
    "browser": {"action": "open_app", "args": {"name": "браузер", "cmd": "@browser"}},
    "youtube": {"action": "open_site", "args": {"url": "https://www.youtube.com", "name": "ютуб"}},
    "explorer": {"action": "open_app", "args": {"name": "проводник", "cmd": "explorer.exe"}},
    "vol_up": {"action": "volume", "args": {"delta": 10}},
    "vol_down": {"action": "volume", "args": {"delta": -10}},
    "mute": {"action": "volume", "args": {"mute": True}},
    "play": {"action": "media", "args": {"key": "play"}},
    "next": {"action": "media", "args": {"key": "next"}},
    "prev": {"action": "media", "args": {"key": "prev"}},
    "lock": {"action": "lock", "args": {}},
    "sleep": {"action": "sleep", "args": {}},
    "shutdown": {"action": "shutdown", "args": {}},
    "restart": {"action": "restart", "args": {}},
    "cancel_shutdown": {"action": "cancel_shutdown", "args": {}},
}


@app.post("/command")
async def command(request: Request):
    """{"quick": "vol_up"} | {"text": "открой ютуб"} | {"action": "...", "args": {...}}"""
    body = await request.json()
    if body.get("quick") == "stop":
        if "stop" in hooks:
            hooks["stop"]()
        return {"ok": True, "reply": "Молчу."}
    if body.get("quick") == "mic_pause":
        fn = hooks.get("mic_pause")
        if not fn:
            return {"ok": False, "reply": "Голосовой модуль не запущен."}
        paused = await asyncio.to_thread(fn, None)
        return {"ok": True, "reply": "Микрофон на паузе." if paused else "Микрофон снова слушает.", "paused": paused}
    if body.get("text"):
        got = await handle_command_text(body["text"])
        if not got:
            return {"ok": False, "reply": "Это не похоже на команду. Спроси в чате."}
        reply, extra = got
        return {"ok": True, "reply": reply, **extra}
    cmd = QUICK.get(body.get("quick", "")) or {"action": body.get("action"), "args": body.get("args") or {}}
    if cmd["action"] in commands.DANGEROUS:
        c = commands.request_confirm(cmd)
        return {"ok": True, "reply": c["question"], "confirm": c}
    if cmd["action"] not in SAFE_ACTIONS:
        raise HTTPException(400, "Неизвестная команда")
    try:
        reply = await asyncio.to_thread(commands.execute, cmd)
    except Exception as e:
        return {"ok": False, "reply": f"Не получилось: {e}"}
    return {"ok": True, "reply": reply}


@app.post("/confirm")
async def confirm(request: Request):
    body = await request.json()
    ok, reply = await asyncio.to_thread(commands.confirm, body.get("id", ""), body.get("text", ""))
    return {"ok": ok, "reply": reply}


@app.post("/files/open")
async def files_open(request: Request):
    """Открыть найденный файл (или показать его в папке). Только то, что ассистент сам показал в результатах."""
    body = await request.json()
    ok = await asyncio.to_thread(filesearch.open_path, str(body.get("path", "")), bool(body.get("reveal")))
    return {"ok": ok}


@app.get("/remind")
async def remind_list():
    return {"items": [{**i, "say": reminders.describe(i)} for i in reminders.list_all()]}


@app.post("/remind")
async def remind_add(request: Request):
    """{"text": "через 10 минут проверить почту"} или {"in_seconds": 600, "text": "..."} или {"at": unix, "text": ...}"""
    body = await request.json()
    if "in_seconds" in body:
        item = reminders.add_at(time.time() + float(body["in_seconds"]), body.get("text", ""))
    elif "at" in body:
        item = reminders.add_at(float(body["at"]), body.get("text", ""))
    else:
        phrase = body.get("text", "")
        if not re.match(r"^\s*(напомни|таймер|поставь|засеки)", phrase, re.I):
            phrase = "напомни " + phrase
        item = reminders.add(commands.normalize(phrase))
    if not item:
        raise HTTPException(400, "Не понял время. Пример: «через 10 минут проверить почту»")
    return {"ok": True, "item": item, "reply": reminders.describe(item)}


@app.delete("/remind/{rid}")
async def remind_del(rid: str):
    return {"ok": reminders.delete(rid)}


@app.get("/status")
async def status():
    alive = await llm.ollama_alive()
    model = await llm.pick_model() if alive else None
    voice = hooks["voice"]() if "voice" in hooks else {"running": False}
    return {
        "ok": True, "name": "ULTRON", "version": VERSION,
        "persona": persona.info(), "facts": len(memory.facts()), "pc": platform.node(),
        "port": int(config.get("ALTRON_PORT")),
        "uptime": int(time.time() - STARTED), "time": time.time(),
        "brain": {"ollama": alive and not claude.active(), "model": model, "claude": llm.claude_enabled(),
                  "claude_mode": config.get("CLAUDE_MODE"), "cloud": claude.active()},
        "voice": voice, "whisper": speech.whisper_device(),
        "reminders": len(reminders.list_all()), "pending_confirms": commands.pending_count(),
        "tunnel": tunnel.status(),
    }


@app.get("/tts")
async def tts(text: str, emotion: str = "", persona: str = ""):
    data, mime = await speech.synth(text[:1500], mood=emotion or None, who=persona or None)
    return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})


@app.post("/stt")
async def stt(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > 15_000_000:
        raise HTTPException(413, "Слишком длинная запись")
    try:
        text = await asyncio.to_thread(speech.transcribe, data)
    except Exception as e:
        log.exception("stt failed")
        raise HTTPException(500, f"Не удалось распознать: {e}")
    return {"text": text}


@app.get("/events")
async def events(request: Request):
    q: asyncio.Queue = asyncio.Queue()
    bus.subs.add(q)

    async def gen():
        try:
            yield "retry: 5000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=20)
                    yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            bus.subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/settings")
async def settings_get():
    models = await llm.installed_models()
    return {"settings": config.all_editable(), "models": models, "data_dir": str(config.DATA),
            "voices": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"], "claude_key_set": llm.claude_enabled(),
            "personas": persona.all_info(), "facts": memory.facts()}


@app.post("/settings")
async def settings_set(request: Request):
    body = await request.json()
    new = config.update(body)
    if "REMOTE_TUNNEL" in body:
        port = int(config.get("ALTRON_PORT"))
        if body["REMOTE_TUNNEL"] == "cloudflare":
            await asyncio.to_thread(tunnel.start, port)
        else:
            await asyncio.to_thread(tunnel.stop)
    if "on_settings" in hooks:
        hooks["on_settings"](new)
    return {"ok": True, "settings": new, "tunnel": tunnel.status()}


@app.post("/tunnel")
async def tunnel_toggle(request: Request):
    body = await request.json()
    on = bool(body.get("on"))
    config.update({"REMOTE_TUNNEL": "cloudflare" if on else "off"})
    st = await asyncio.to_thread(tunnel.start if on else (lambda _p: tunnel.stop() or tunnel.status()),
                                 int(config.get("ALTRON_PORT")))
    return st


@app.get("/history")
async def history_get():
    d = memory.get()
    for m in d["messages"]:   # старые ответы показываем без «мистер хозяин» и смайликов
        if m["role"] == "assistant":
            m["content"] = memory.scrub(m["content"])
    d["summary"] = memory.scrub(d["summary"])
    return d


@app.delete("/history")
async def history_clear():
    memory.clear()
    return {"ok": True}


AVATARS = config.DATA / "avatars"
AVATARS.mkdir(exist_ok=True)


@app.get("/avatar/{key}")
async def avatar(key: str):
    """Своя картинка персонажа: %APPDATA%\\ALTRON\\avatars\\ultron.png/.jpg/.webp."""
    if key not in persona.PERSONAS:
        raise HTTPException(404)
    for ext, mime in (("png", "image/png"), ("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("webp", "image/webp")):
        f = AVATARS / f"{key}.{ext}"
        if f.exists() and f.stat().st_size < 8_000_000:
            return Response(f.read_bytes(), media_type=mime, headers={"Cache-Control": "no-cache"})
    raise HTTPException(404)


@app.get("/memory")
async def memory_get():
    return {"facts": memory.facts(), "full": memory.facts_full()}


@app.delete("/memory")
async def memory_clear(request: Request):
    q = request.query_params.get("q")
    if q:
        return {"ok": True, "removed": memory.forget(q)}
    memory.forget_all()
    return {"ok": True}


@app.put("/memory")
async def memory_edit(request: Request):
    """Правка факта из панели: {"old": "...", "new": "..."} (new пустой — удалить), {"add": "..."} — добавить."""
    body = await request.json()
    if body.get("add"):
        return {"ok": memory.remember(str(body["add"]), source="user"), "facts": memory.facts_full()}
    ok = memory.edit_fact(str(body.get("old", "")), str(body.get("new", "")))
    return {"ok": ok, "facts": memory.facts_full()}


# ---------------------------------------------------------------- панель U.L.T.R.O.N.

def _hook(name, *args):
    """Вызвать функцию приложения для ПК (если ядро запущено внутри него)."""
    if name in hooks:
        try:
            return hooks[name](*args)
        except Exception as e:
            log.warning("hook %s failed: %s", name, e)
    return None


@app.get("/dashboard")
async def dashboard_all():
    w = await dashboard.weather()
    sysinfo = await asyncio.to_thread(dashboard.system)
    rem = [{"id": r["id"], "text": r["text"], "when": reminders.when_text(r), "alarm": bool(r.get("alarm")),
            "timer": bool(r.get("timer"))} for r in reminders.list_all()[:6]]
    return {"weather": w, "system": sysinfo, "plan": planner.plan(), "reminders": rem,
            "projects": planner.projects()[:5], "modes": modes.all_modes(), "persona": persona.info(),
            "devices": _hook("devices") or {"mic": None, "camera": None},
            "settings": {k: config.get(k) for k in ("HOME_CITY", "CLAP_ENABLED", "CAMERA_ALLOWED", "WAKE_ENABLED")},
            "features": {}}


@app.get("/system")
async def system_now():
    return await asyncio.to_thread(dashboard.system)


@app.get("/weather")
async def weather_now(force: int = 0):
    return {"weather": await dashboard.weather(bool(force))}


@app.get("/perf")
async def perf():
    data = await dashboard.performance()
    data["app"] = _hook("perf") or {}
    return data


@app.get("/greeting")
async def greeting_now():
    return {"text": dashboard.greeting(await dashboard.weather())}


@app.get("/plan")
async def plan_list():
    return {"plan": planner.plan()}


@app.post("/plan")
async def plan_add(request: Request):
    body = await request.json()
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "пустой пункт")
    planner.add(text)
    return {"plan": planner.plan()}


@app.patch("/plan/{item_id}")
async def plan_done(item_id: str, request: Request):
    body = await request.json()
    planner.set_done(item_id, bool(body.get("done", True)))
    return {"plan": planner.plan()}


@app.delete("/plan/{item_id}")
async def plan_del(item_id: str):
    planner.remove(item_id)
    return {"plan": planner.plan()}


@app.get("/modes")
async def modes_list():
    return {"modes": modes.all_modes()}


@app.post("/modes/run")
async def modes_run(request: Request):
    """Кнопки Quick Actions: тот же сценарий, что и голосом, ответ потоком (как /chat)."""
    body = await request.json()
    key = str(body.get("key", ""))
    phrase = {"home": "я пришёл", "work": "давай начнём работу"}.get(key, f"включи режим {modes.BUILTIN.get(key, key).lower()}")
    return StreamingResponse(chat_stream(phrase, None, "hud"), media_type="application/x-ndjson")


@app.delete("/modes/{key}")
async def modes_delete(key: str):
    return {"ok": modes.delete_custom(key), "modes": modes.all_modes()}


@app.get("/projects")
async def projects_list():
    return {"projects": planner.projects()[:15], "tasks": planner.task_history(20)}


@app.get("/room/state")
async def room_state():
    return agentroom.state()


@app.get("/room/models")
async def room_models():
    try:
        return {"models": await agentroom.models()}
    except Exception as e:
        raise HTTPException(502, f"OpenRouter недоступен: {str(e)[:120]}")


@app.post("/room/run")
async def room_run(request: Request):
    body = await request.json()
    task = str(body.get("task") or "").strip()
    if not task:
        raise HTTPException(400, "пустая задача")
    if not agentroom.ready():
        raise HTTPException(400, "ключ OpenRouter не задан")
    if agentroom.busy():
        raise HTTPException(409, "команда уже занята")
    folder = ""
    if body.get("project"):                          # «Доработать» из портфолио
        p = portfolio.get(str(body["project"]))
        if p is None:
            raise HTTPException(404, "проект не найден")
        folder = str(p)
    elif agentroom.asks() and not body.get("now"):
        return {"ok": True, "questions": await agentroom.interview(task)}
    if not agentroom.start(task, "", folder):
        raise HTTPException(409, "команда уже занята")
    return {"ok": True}


@app.get("/openrouter/quota")
async def openrouter_quota():
    return {"quota": await agentroom.quota()}


@app.get("/news")
async def news_feed(cat: str = "all", force: int = 0):
    if force:
        await news.refresh(True)
    return await news.feed(cat)


@app.post("/news/open")
async def news_open(request: Request):
    """Открыть новость в браузере — только ссылку из нашей же ленты."""
    url = str((await request.json()).get("url") or "")
    if not news.known_url(url):
        raise HTTPException(400, "неизвестная ссылка")
    import webbrowser
    await asyncio.to_thread(webbrowser.open, url)
    return {"ok": True}


@app.get("/portfolio")
async def portfolio_list():
    items = await asyncio.to_thread(portfolio.projects)
    pub, jobs = publish.published(), publish.state()
    for it in items:
        it["url"] = (pub.get(it["name"]) or {}).get("url", "")
        it["github"] = (pub.get(it["name"]) or {}).get("github", "")
        it["vercel"] = (pub.get(it["name"]) or {}).get("vercel", "")
        it["published"] = (pub.get(it["name"]) or {}).get("ts", 0)
        it["publish"] = jobs.get(it["name"]) or None
    return {"projects": items, "root": str(portfolio.root()), "vercel_user": publish.vercel_user()}


@app.post("/publish")
async def publish_run(request: Request):
    """Опубликовать веб-проект на Vercel (подтверждение — в интерфейсе)."""
    body = await request.json()
    name = str(body.get("name") or "")
    proj = portfolio.get(name)
    if proj is None:
        j = agentroom.state().get("job") or {}
        if name == "__room__" and j.get("folder") and Path(j["folder"]).is_dir():
            proj = Path(j["folder"])
        else:
            raise HTTPException(404, "проект не найден")
    ok, msg = publish.start(proj, "vercel" if body.get("target") == "vercel" else "github")
    return {"ok": ok, "text": msg, "name": proj.name}


@app.post("/github/login")
async def github_login():
    return {"ok": True, "text": await asyncio.to_thread(publish.login)}


@app.get("/github/summary")
async def github_summary(force: int = 0):
    return await asyncio.to_thread(publish.summary, bool(force))


@app.post("/github/open")
async def github_open(request: Request):
    """Открыть репозиторий из сводки (только github.com)."""
    body = await request.json()
    url = str(body.get("url") or "")
    if not re.match(r"^https://github\.com/[\w.\-]+(/[\w.\-]+)?/?$", url):
        raise HTTPException(400, "это не ссылка на GitHub")
    import webbrowser
    await asyncio.to_thread(webbrowser.open, url)
    return {"ok": True}


@app.get("/github/user")
async def github_user():
    return {"user": await asyncio.to_thread(publish.gh_user), "cli": bool(publish.gh_path())}


@app.get("/publish/state")
async def publish_state():
    return {"jobs": publish.state(), "published": publish.published()}




@app.get("/vision/state")
async def vision_state():
    return vision.state()


@app.post("/vision")
async def vision_set(request: Request):
    """Включить/выключить всегда-включённое зрение, сменить режим или поставить на паузу."""
    body = await request.json()
    kw = {}
    if "enabled" in body:
        kw["on"] = bool(body["enabled"])
    if body.get("mode") in ("eco", "balanced", "performance"):
        kw["mode"] = body["mode"]
    if "paused" in body:
        kw["paused"] = bool(body["paused"])
    return vision.configure(**kw)


@app.get("/portfolio/thumb/{name}")
async def portfolio_thumb(name: str):
    from fastapi.responses import FileResponse
    t = portfolio.thumb_path(name)
    if not t:
        raise HTTPException(404, "нет превью")
    return FileResponse(str(t), media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.post("/portfolio/open")
async def portfolio_open(request: Request):
    body = await request.json()
    p = portfolio.get(str(body.get("name") or ""))
    if p is None:
        raise HTTPException(404, "проект не найден")
    if body.get("what") in ("site", "github", "vercel"):
        rec = publish.published().get(p.name) or {}
        url = rec.get({"github": "github", "vercel": "vercel"}.get(body.get("what"), "url"), "")
        if not url.startswith("https://"):
            raise HTTPException(404, "проект ещё не опубликован")
        import webbrowser
        await asyncio.to_thread(webbrowser.open, url)
        res = f"открыт сайт {url}"
    elif body.get("what") == "browser" and (p / "index.html").exists():
        res = await asyncio.to_thread(agent.t_open_in_browser, str(p / "index.html"))
    elif body.get("what") == "folder":
        await asyncio.to_thread(os.startfile, str(p))
        res = f"открыта папка {p.name}"
    else:
        res = await asyncio.to_thread(agent.t_open_in_vscode, str(p))
    return {"ok": not res.startswith(("нет", "не ", "VS Code не")), "text": res}


@app.post("/room/answer")
async def room_answer(request: Request):
    body = await request.json()
    text, started = agentroom.answer(str(body.get("answers") or "").strip() or "на твой вкус")
    if started:
        bus.publish({"type": "room", "started": True})
    return {"ok": started, "text": emotion.clean(text)[0]}


@app.post("/room/cancel")
async def room_cancel():
    agentroom.cancel()
    return {"ok": True}


@app.post("/room/open")
async def room_open(request: Request):
    """Открыть готовый проект: папку в VS Code или страницу в браузере."""
    body = await request.json()
    job = agentroom.state().get("job") or {}
    folder, entry = job.get("folder") or "", job.get("entry") or ""
    if not folder:
        raise HTTPException(404, "проекта ещё нет")
    if body.get("what") == "browser" and entry.endswith(".html"):
        res = await asyncio.to_thread(agent.t_open_in_browser, entry)
    else:
        res = await asyncio.to_thread(agent.t_open_in_vscode, folder)
    return {"ok": not res.startswith(("нет", "не ", "VS Code не")), "text": res}


@app.post("/mascot/look")
async def mascot_look():
    """Маскот: разобрать только что снятый экран (снимок делает приложение по Ctrl+Alt+V)."""
    img = screen.recent(30)
    if not img:
        if sys.platform != "win32":
            raise HTTPException(400, "снимок экрана доступен только на ПК")
        img = await asyncio.to_thread(screen.capture)
    screen.forget()
    return await mascot.look(img)


@app.post("/mascot/go")
async def mascot_go():
    """Вызвать маскота кнопкой (как Ctrl+Alt+V)."""
    fn = hooks.get("mascot")
    if not fn:
        raise HTTPException(503, "маскот есть только в приложении для ПК")
    threading.Thread(target=fn, daemon=True).start()
    return {"ok": True}


@app.get("/brain/catalog")
async def brain_catalog():
    """«Режим Ультрона»: Claude (Haiku / Sonnet / Opus) и все бесплатные модели (OpenRouter, Groq, Gemini)."""
    return await brains.catalog()


@app.post("/brain/select")
async def brain_select(request: Request):
    body = await request.json()
    prov = str(body.get("provider") or "")
    if prov in brains.PROVIDERS and not brains.has_key(prov):
        return {"ok": False, "current": brains.current(),
                "text": f"нужен ключ {brains.PROVIDERS[prov]['name'].split(' ·')[0]} — добавьте его ниже"}
    try:
        cur = brains.select(prov, str(body.get("model") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    bus.publish({"type": "brain", **cur})
    return {"ok": True, "current": cur}


@app.post("/openrouter/check")
async def openrouter_check():
    """Проверить ключ OpenRouter (бесплатный запрос) и, если мозг идёт через OpenRouter, — сам мозг."""
    ok, text = await agentroom.check()
    if ok and claude.provider() == "openrouter":
        ok2, t2 = await claude.check()
        text += "; мозг: " + t2
        ok = ok and ok2
    return {"ok": ok, "text": text, "provider": claude.provider(), "model": claude.model()}


def _room_done(res: dict):
    """Команда закончила — Ультрон сообщает итог (голосом через хук приложения)."""
    text = res.get("summary") or ""
    if res.get("ok") and res.get("folder"):
        text = f"Команда закончила. {text} Файлы в папке {Path(res['folder']).name}."
        entry = res.get("entry") or ""
        if entry.endswith(".html") and config.get_bool("ROOM_OPEN_RESULT"):
            try:                                        # сразу показываем результат в браузере
                agent.t_open_in_browser(entry)
                text += " Открыл в браузере — смотрите."
            except Exception as e:
                log.warning("open result failed: %s", e)
    bus.publish({"type": "room", "ok": res.get("ok"), "text": text, "folder": res.get("folder", "")})
    memory.add("assistant", text, persona=persona.current_key())
    fn = hooks.get("room") or hooks.get("notice")
    if fn:
        threading.Thread(target=fn, args=(text,), daemon=True).start()


agentroom._notify = _room_done


@app.post("/claude/check")
async def claude_check():
    """Проверить ключ Claude коротким запросом (стоит долю цента)."""
    ok, text = await claude.check()
    return {"ok": ok, "text": text, "cloud": claude.active(), "model": claude.model()}


@app.get("/secret")
async def secret_get():
    return {k: config.secret_status(k) for k in config.SECRET_KEYS}


@app.post("/secret")
async def secret_set(request: Request):
    """Ключи API (Claude, ElevenLabs): сохраняются зашифрованными (DPAPI), обратно не отдаются."""
    body = await request.json()
    name = str(body.get("name") or "ANTHROPIC_API_KEY")
    if name not in config.SECRET_KEYS:
        raise HTTPException(400, "неизвестный ключ")
    config.set_secret(name, str(body.get("value", "")).strip())
    if name == "ELEVENLABS_API_KEY":
        speech._eleven_state.update(bad_key=None, bad_until=0.0)
    return {k: config.secret_status(k) for k in config.SECRET_KEYS}


@app.post("/eleven/check")
async def eleven_check():
    """Проверить ключ ElevenLabs: тариф, остаток символов, список голосов."""
    return await speech.eleven_check()


@app.post("/eleven/test")
async def eleven_test():
    """Озвучить пробную фразу голосом ElevenLabs (в обход запасного голоса, чтобы было честно)."""
    if not speech.eleven_key():
        raise HTTPException(400, "ключ ElevenLabs не задан")
    try:
        data, mime = await speech._eleven("Слушаю вас. Голос ElevenLabs подключён.", "calm")
    except Exception as e:
        raise HTTPException(502, str(e)[:200])
    return Response(content=data, media_type=mime)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _autostart_cmd() -> str:
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{config.ROOT / "altron-desktop" / "app.py"}"'


@app.get("/startup")
async def startup_get():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val = winreg.QueryValueEx(k, "ALTRON")[0]
        return {"autostart": True, "cmd": val}
    except OSError:
        return {"autostart": False}


@app.post("/startup")
async def startup_set(request: Request):
    """Запуск вместе с Windows — та же запись реестра, что ставит установщик (HKCU\\…\\Run\\ALTRON)."""
    import winreg
    on = bool((await request.json()).get("autostart"))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "ALTRON", 0, winreg.REG_SZ, _autostart_cmd())
        else:
            try:
                winreg.DeleteValue(k, "ALTRON")
            except OSError:
                pass
    return await startup_get()


@app.get("/camera/stream")
async def camera_stream(request: Request):
    """Живая картинка камеры для панели (MJPEG, до 30 к/с). Только с этого компьютера — по сети камера не уходит."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1") or request.headers.get("cf-connecting-ip"):
        raise HTTPException(403, "камера доступна только на этом ПК")

    async def gen():
        last, idle = -1, 0.0
        # клиент закрыл картинку — Starlette сам прервёт генератор (is_disconnected() тут срабатывал после 1-го кадра)
        while True:
            got = _hook("camera_jpeg")
            if got and got[1] and got[0] != last:
                last, idle = got[0], 0.0
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(got[1])).encode() +
                       b"\r\n\r\n" + got[1] + b"\r\n")
            else:
                idle += 0.015
                if idle > 5:                     # камера выключена — поток закрываем
                    break
            await asyncio.sleep(0.015)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


@app.post("/device/{name}")
async def device_toggle(name: str, request: Request):
    """Камера / режим жестов / хлопки / компактный режим — выполняет приложение для ПК."""
    body = await request.json()
    res = _hook("device", name, body)
    if res is None:
        raise HTTPException(409, "доступно только в приложении на ПК")
    return res


@app.post("/ui/show")
async def ui_show():
    if "show" in hooks:
        threading.Thread(target=hooks["show"], daemon=True).start()  # не блокируем сервер
        return {"ok": True}
    return {"ok": False}


# ---------------------------------------------------------------- фоновые задачи

_noticed: dict = {}     # какое предупреждение когда уже говорили


async def _watchdog():
    """Инициатива: раз в 5 минут смотрим батарею, диск и память; есть реальный повод — коротко предупреждаем.
    Экран и окна здесь не смотрим. Одно и то же предупреждение — не чаще раза в 2 часа."""
    await asyncio.sleep(60)
    while True:
        try:
            if config.get_bool("PROACTIVE"):
                for tip in await asyncio.to_thread(context.advice):
                    key = tip.split()[0]
                    if time.time() - _noticed.get(key, 0) < 7200:
                        continue
                    _noticed[key] = time.time()
                    log.info("notice: %s", tip)
                    bus.publish({"type": "notice", "text": tip})
                    if "notice" in hooks:
                        threading.Thread(target=hooks["notice"], args=(tip,), daemon=True).start()
        except Exception:
            log.exception("watchdog")
        await asyncio.sleep(300)


async def _scheduler():
    while True:
        try:
            for item in reminders.pop_due():
                log.info("reminder due: %s", item["text"])
                evt = {"type": "reminder", "id": item["id"], "text": item["text"], "timer": item.get("timer")}
                bus.publish(evt)
                if "reminder" in hooks:
                    threading.Thread(target=hooks["reminder"], args=(item,), daemon=True).start()
        except Exception:
            log.exception("scheduler")
        await asyncio.sleep(1)


def _autopilot_narrate(stage: str, text: str = ""):
    fn = hooks.get("autopilot")
    if fn:
        threading.Thread(target=fn, args=(stage, text), daemon=True).start()


@app.post("/autopilot/stop")
async def autopilot_stop():
    tasks.cancel_all()
    return {"ok": True}




def _publish_changed(job: dict):
    evt = {"type": "publish", **job}
    bus.publish(evt)
    if hooks.get("emit"):
        hooks["emit"](evt)                              # окна на ПК: тост со ссылкой, обновить портфолио
    st = job.get("state")
    if st == "error":
        if hooks.get("notice"):
            threading.Thread(target=hooks["notice"], args=(job.get("text", "Публикация не удалась."),), daemon=True).start()
    elif st == "done":
        threading.Thread(target=_publish_live, args=(dict(job),), daemon=True).start()


def _publish_live(job: dict):
    """Ждём, пока GitHub Pages соберёт сайт, — потом открываем его и говорим ссылку."""
    import urllib.request
    import webbrowser
    url, gh = job.get("url") or "", job.get("github") or ""
    site = url if ".github.io" in url or ".vercel.app" in url else ""
    if hooks.get("emit"):
        if job.get("target") == "vercel":
            hooks["emit"]({"type": "sys", "text": f"▲ «{job['name']}» на Vercel: {site or url}"})
        else:
            hooks["emit"]({"type": "sys", "text": f"🌐 «{job['name']}» на GitHub: {gh or url}" + (f"\nСайт: {site}" if site else "")})
    ok = False
    if site:
        for _ in range(60):                             # до 5 минут
            try:
                with urllib.request.urlopen(urllib.request.Request(site, headers={"User-Agent": "ULTRON"}), timeout=10) as r:
                    if r.status == 200:
                        ok = True
                        break
            except Exception:
                pass
            time.sleep(5)
    target = site if ok else (gh or url)
    if target.startswith("https://"):
        webbrowser.open(target)
    msg = (f"Сайт «{job['name']}» готов и открыт в браузере. Ссылка в чате и в портфолио." if ok else
           (f"Сайт «{job['name']}» выложен на Vercel, но пока не открывается — загляни через минуту." if job.get("target") == "vercel" else
            f"Проект «{job['name']}» залит на GitHub, открыл репозиторий." + (" Сайт ещё собирается — загляни через пару минут." if site else "")))
    if hooks.get("notice"):
        hooks["notice"](msg)


@app.on_event("startup")
async def _startup():
    bus.loop = asyncio.get_running_loop()
    asyncio.create_task(_scheduler())
    asyncio.create_task(_watchdog())
    tasks.narrate = _autopilot_narrate
    publish.on_change = _publish_changed
    vision.start(lambda evt: hooks["emit"](evt) if hooks.get("emit") else bus.publish(evt))   # всегда-включённое зрение
    asyncio.create_task(llm.ensure_ollama())
    filesearch.warmup()          # список имён файлов — в фоне, для быстрого поиска
    n = config.protect_env_secrets()   # ключи API в .env — только в зашифрованном виде
    if n:
        log.info("encrypted %d secret(s) in .env", n)
    if config.get("REMOTE_TUNNEL") == "cloudflare":
        threading.Thread(target=tunnel.start, args=(int(config.get("ALTRON_PORT")),), daemon=True).start()
    log.info("ULTRON core %s started", VERSION)


@app.on_event("shutdown")
async def _shutdown():
    tunnel.stop()


MOBILE = config.ROOT / "altron-mobile"
if MOBILE.exists():
    app.mount("/app", StaticFiles(directory=str(MOBILE), html=True), name="app")


# ---------------------------------------------------------------- запуск

def make_server():
    import uvicorn
    cfg = uvicorn.Config(app, host=config.get("ALTRON_HOST"), port=int(config.get("ALTRON_PORT")),
                         log_config=None, access_log=False, timeout_keep_alive=30)
    return uvicorn.Server(cfg)


if __name__ == "__main__":
    print(f"ULTRON core: http://127.0.0.1:{config.get('ALTRON_PORT')}  (данные: {config.DATA})")
    make_server().run()
