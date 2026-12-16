"""Данные для панели U.L.T.R.O.N.: погода, состояние системы, производительность, приветствие.

Всё — реальные значения: psutil (процессор, память, диск, батарея, сеть, процессы), nvidia-smi (видеокарта),
Open-Meteo (погода, без ключей), Ollama /api/ps (какая модель загружена).
Тяжёлые вещи кешируются: погода — 15 минут, видеокарта — 3 секунды, процессы — 5 секунд.
"""
import asyncio
import datetime as dt
import logging
import os
import random
import re
import shutil
import subprocess
import threading
import time

import httpx

import config

log = logging.getLogger("altron.dashboard")
CREATE_NO_WINDOW = 0x08000000

# ---------------------------------------------------------------- погода

WMO_ICON = {0: "clear", 1: "clear", 2: "partly", 3: "cloudy", 45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle",
            55: "drizzle", 61: "rain", 63: "rain", 65: "rain", 66: "rain", 67: "rain", 71: "snow", 73: "snow",
            75: "snow", 77: "snow", 80: "rain", 81: "rain", 82: "rain", 85: "snow", 86: "snow", 95: "storm",
            96: "storm", 99: "storm"}
_weather = {"data": None, "ts": 0.0, "city": None}
_weather_locks: dict = {}


def _weather_lock() -> asyncio.Lock:
    """Свой замок на каждый цикл событий: погоду спрашивают и сервер, и потоки через asyncio.run."""
    loop = asyncio.get_running_loop()
    lk = _weather_locks.get(id(loop))
    if lk is None:
        if len(_weather_locks) > 8:
            _weather_locks.clear()
        lk = _weather_locks[id(loop)] = asyncio.Lock()
    return lk


async def weather(force: bool = False) -> dict | None:
    """Текущая погода и прогноз на 4 дня для HOME_CITY (кеш 15 минут)."""
    import websearch
    city = config.get("HOME_CITY") or "Ташкент"
    async with _weather_lock():
        if not force and _weather["data"] and _weather["city"] == city and time.time() - _weather["ts"] < 900:
            return _weather["data"]
        try:
            async with httpx.AsyncClient(headers=websearch.UA, timeout=8) as c:
                place = await websearch._geocode(c, city)
                if not place:
                    return _weather["data"]
                r = await c.get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
                    "forecast_days": 4, "wind_speed_unit": "ms",
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,is_day",
                    "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max"})
                d = r.json()
        except Exception as e:
            log.info("weather failed: %s", e)
            return _weather["data"]
        cur, day = d["current"], d["daily"]
        days = []
        for i in range(min(4, len(day["time"]))):
            date = dt.date.fromisoformat(day["time"][i])
            days.append({"date": day["time"][i], "label": ["Сегодня", "Завтра"][i] if i < 2 else
                         ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][date.weekday()],
                         "min": round(day["temperature_2m_min"][i]), "max": round(day["temperature_2m_max"][i]),
                         "icon": WMO_ICON.get(day["weather_code"][i], "cloudy"),
                         "text": websearch.WMO.get(day["weather_code"][i], ""),
                         "rain": day["precipitation_probability_max"][i]})
        data = {"city": place.get("name", city), "country": place.get("country", ""),
                "temp": round(cur["temperature_2m"]), "feels": round(cur["apparent_temperature"]),
                "humidity": cur["relative_humidity_2m"], "wind": round(cur["wind_speed_10m"], 1),
                "icon": WMO_ICON.get(cur["weather_code"], "cloudy"), "is_day": bool(cur.get("is_day", 1)),
                "text": websearch.WMO.get(cur["weather_code"], ""), "days": days,
                "updated": time.strftime("%H:%M")}
        _weather.update(data=data, ts=time.time(), city=city)
        return data


# ---------------------------------------------------------------- система

_gpu = {"data": None, "ts": 0.0}
_net = {"bytes": None, "ts": 0.0, "rate": (0.0, 0.0)}
_procs = {"data": None, "ts": 0.0}
_lock = threading.Lock()


def gpu() -> dict | None:
    """Видеокарта NVIDIA через nvidia-smi (кеш 3 с). Нет nvidia-smi — None."""
    if time.time() - _gpu["ts"] < 3:
        return _gpu["data"]
    _gpu["ts"] = time.time()
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                             creationflags=CREATE_NO_WINDOW).stdout.strip().splitlines()[0]
        name, util, used, total, temp = [x.strip() for x in out.split(",")]
        _gpu["data"] = {"name": name.replace("NVIDIA GeForce ", ""), "util": int(util), "mem_used": int(used),
                        "mem_total": int(total), "temp": int(temp)}
    except Exception as e:
        log.debug("nvidia-smi failed: %s", e)
        _gpu["data"] = None
    return _gpu["data"]


def network() -> dict:
    import psutil
    io = psutil.net_io_counters()
    now = time.time()
    with _lock:
        if _net["bytes"] and now - _net["ts"] > 0.5:
            dtm = now - _net["ts"]
            _net["rate"] = ((io.bytes_recv - _net["bytes"][0]) / dtm, (io.bytes_sent - _net["bytes"][1]) / dtm)
        if not _net["bytes"] or now - _net["ts"] > 0.5:
            _net["bytes"], _net["ts"] = (io.bytes_recv, io.bytes_sent), now
    up = any(s.isup for n, s in psutil.net_if_stats().items() if not n.lower().startswith(("loopback", "vethernet")))
    return {"online": up, "down_kbps": round(_net["rate"][0] / 1024), "up_kbps": round(_net["rate"][1] / 1024)}


def system() -> dict:
    """Снимок системы для панели (быстро: ~10 мс, видеокарта из кеша)."""
    import psutil
    vm = psutil.virtual_memory()
    out = {"cpu": psutil.cpu_percent(interval=None), "ram_pct": vm.percent,
           "ram_used": round(vm.used / 1024 ** 3, 1), "ram_total": round(vm.total / 1024 ** 3, 1),
           "gpu": gpu(), "net": network(), "time": time.time()}
    try:
        du = psutil.disk_usage((os.getenv("SystemDrive") or "C:") + "\\")
        out["disk"] = {"pct": du.percent, "used": round(du.used / 1024 ** 3), "total": round(du.total / 1024 ** 3),
                       "free": round(du.free / 1024 ** 3)}
    except Exception:
        out["disk"] = None
    try:
        b = psutil.sensors_battery()
        out["battery"] = {"pct": round(b.percent), "plugged": bool(b.power_plugged)} if b else None
    except Exception:
        out["battery"] = None
    return out


def processes(n: int = 8) -> list:
    """Самые тяжёлые программы (кеш 5 с)."""
    if _procs["data"] is not None and time.time() - _procs["ts"] < 5:
        return _procs["data"]
    import context
    top = context.top_processes(n)
    data = [{"app": p["app"], "name": p["name"], "ram_mb": round(p["ram"] / 1024 ** 2), "cpu": round(p["cpu"], 1),
             "count": p["count"]} for p in top["ram"]]
    _procs.update(data=data, ts=time.time())
    return data


async def performance() -> dict:
    """Страница Performance Monitor: сам Альтрон, его модели, система."""
    import psutil
    me = psutil.Process()
    with me.oneshot():
        mine = {"pid": me.pid, "ram_mb": round(me.memory_info().rss / 1024 ** 2),
                "private_mb": round(getattr(me.memory_info(), "private", me.memory_info().rss) / 1024 ** 2),
                "cpu": me.cpu_percent(interval=None), "threads": me.num_threads()}
    loaded = []
    import claude
    if claude.active():
        loaded.append({"name": claude.model(), "size_gb": 0, "vram_gb": 0, "until": "облако " + {"anthropic": "Anthropic", "openrouter": "OpenRouter", "groq": "Groq", "gemini": "Google"}.get(claude.provider(), "")})
    try:
        if claude.active():
            raise RuntimeError("облачный мозг — локальная модель не используется")
        import llm
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(llm.ollama_url() + "/api/ps")
            for m in r.json().get("models", []):
                loaded.append({"name": m["name"], "size_gb": round(m.get("size", 0) / 1024 ** 3, 1),
                               "vram_gb": round(m.get("size_vram", 0) / 1024 ** 3, 1), "until": m.get("expires_at", "")[11:16]})
    except Exception:
        pass
    llama = []
    for p in psutil.process_iter(["name", "memory_info"]):
        if (p.info["name"] or "").lower() in ("llama-server.exe", "ollama.exe", "ollama app.exe"):
            try:
                llama.append({"name": p.info["name"], "ram_mb": round(p.info["memory_info"].rss / 1024 ** 2)})
            except Exception:
                pass
    import speech
    return {"self": mine, "models": loaded, "ollama_procs": llama, "whisper": speech.whisper_device(),
            "keep_alive": config.get("OLLAMA_KEEP_ALIVE"), "system": system(), "processes": processes(8)}


# ---------------------------------------------------------------- приветствие (каждый раз разное)

_last_greet = {"text": ""}


def user_name() -> str:
    import memory
    for f in memory.facts():
        m = re.search(r"(?:зовут|имя)[^\w]{0,3}([А-ЯЁA-Z][а-яёa-z]+)", f)
        if m:
            return m.group(1)
    return ""


def greeting(w: dict | None = None) -> str:
    """«Добрый вечер. Все системы в норме…» — время суток, погода, без повторов подряд."""
    h = dt.datetime.now().hour
    part = ("Доброй ночи" if h < 5 else "Доброе утро" if h < 12 else "Добрый день" if h < 18 else "Добрый вечер")
    name = user_name()
    hello = f"{part}, {name}." if name else f"{part}."
    status = random.choice([
        "Все системы в норме.", "Системы работают штатно.", "Все модули на связи.",
        "Я на месте, всё работает.", "Системы проверены, всё в порядке."])
    wx = ""
    if w:
        wx = random.choice([
            f"{w['city']}: сейчас {w['temp']}°, {str(w['text']).lower()}.",
            f"За окном {w['temp']}°, {w['text']}.",
            f"Погода: {w['temp']}°, {w['text']}."])
    ask = random.choice(["Чем займёмся?", "С чего начнём?", "Что делаем сегодня?", "Над чем работаем?",
                         "Готов, когда скажешь."])
    for _ in range(4):
        text = " ".join(x for x in (hello, random.choice([status, ""]), wx, ask) if x)
        if text != _last_greet["text"]:
            break
    _last_greet["text"] = text
    return text
