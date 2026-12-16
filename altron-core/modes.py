"""Режимы U.L.T.R.O.N.: «я пришёл», «начнём работу», программирование, английский, фокус, игры, кино + свои.

Каждый режим — короткий сценарий из инструментов tools.py (с их проверками и разрешениями) плюс вид панели.
Свой режим создаётся голосом: «создай режим чтение: открой телеграм и сделай громкость 20» —
дальше «включи режим чтение» выполняет это как многошаговую задачу (tasks.py).

Режимы ничего не закрывают и не меняют в системе без спроса: игровой режим только ПОКАЗЫВАЕТ тяжёлые
фоновые программы и предлагает закрыть; фокус-режим открывает настройки «Не беспокоить», а не переключает их сам.
"""
import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path

import config

log = logging.getLogger("altron.modes")
CUSTOM = config.DATA / "modes.json"
CREATE_NO_WINDOW = 0x08000000

BUILTIN = {
    "home": "Я дома",
    "work": "Начало работы",
    "programming": "Программирование",
    "english": "Английский",
    "focus": "Фокус",
    "gaming": "Игры",
    "movie": "Кино",
}

ARRIVE_RE = re.compile(r"^(я\s+)?(пришел|пришла|дома|вернулся|вернулась|тут|здесь|на месте)(\s+домой)?$|"
                       r"^(я\s+)?(пришел|вернулся)\s+домой$|^i'?m\s+(home|back)$", re.I)
WORK_RE = re.compile(r"(давай|давайте|пора|можно)?\s*(начн[её]м|начинаем|приступим|приступаем)\s+(работу|работать)|"
                     r"^(за\s+работу|начинаем|поехали работать|время работать|let'?s (start|get to) work)", re.I)
MODE_WORDS = {
    "programming": r"программ\w*|кодинг\w*|разработк\w*|кодить|код\b|coding|programming",
    "english": r"английск\w*|english|инглиш\w*",
    "focus": r"фокус\w*|сосредоточ\w*|концентрац\w*|focus|не беспокоить",
    "gaming": r"игров\w*|игр[аы]\w*|поиграть|гейм\w*|gaming",
    "movie": r"кино\w*|фильм\w*|movie|посмотреть фильм|киноп\w*",
}
ON_RE = re.compile(r"(включи|запусти|активируй|давай|перейди в|переключи\w* на|хочу|буду|режим|начн[её]м|займ[её]мся|"
                   r"заняться|позанимаемся|enable|start|mode)", re.I)
CREATE_RE = re.compile(r"^(?:создай|сделай|добавь|запомни)\s+(?:новый\s+)?режим\s+[«\"]?([\w\- ]{2,30}?)[»\"]?\s*[:,—-]\s*(.{5,})$", re.I)
CONTINUE_RE = re.compile(r"(продолж\w*|верн[её]мся к|открой)\s+(вчерашн\w*|последн\w*|прошл\w*|недавн\w*)\s+(проект|работ)\w*|"
                         r"продолж\w* (работу|проект) (со? )?вчера|над чем (я )?работал вчера", re.I)


# ---------------------------------------------------------------- свои режимы

def custom() -> dict:
    try:
        return json.loads(CUSTOM.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_custom(name: str, steps: str):
    d = custom()
    d[name.lower().strip()] = {"name": name.strip(), "steps": steps.strip(), "ts": time.time()}
    CUSTOM.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def delete_custom(name: str) -> bool:
    d = custom()
    if d.pop(name.lower().strip(), None) is None:
        return False
    CUSTOM.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def all_modes() -> list:
    out = [{"key": k, "name": v, "custom": False} for k, v in BUILTIN.items() if k not in ("home", "work")]
    out += [{"key": k, "name": v["name"], "custom": True, "steps": v["steps"]} for k, v in custom().items()]
    return out


# ---------------------------------------------------------------- распознавание

def detect(text: str):
    """Фраза → ("builtin", ключ) | ("custom", ключ) | ("create", (имя, шаги)) | ("continue", None) | None."""
    t = (text or "").lower().replace("ё", "е").strip(" .!?")
    t = re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", t)
    if not t:
        return None
    m = CREATE_RE.match(t)
    if m:
        return ("create", (m.group(1).strip(), m.group(2).strip()))
    if ARRIVE_RE.match(t):
        return ("builtin", "home")
    if WORK_RE.search(t) and len(t.split()) <= 7:
        return ("builtin", "work")
    if CONTINUE_RE.search(t):
        return ("continue", None)
    for k, v in custom().items():
        if re.search(rf"\bрежим\w*\s+{re.escape(k)}\b|\b{re.escape(k)}\s+режим", t):
            return ("custom", k)
    if not ON_RE.search(t):
        return None
    for key, pat in MODE_WORDS.items():
        if re.search(rf"\b(?:{pat})", t):
            # «режим кино», «хочу заниматься английским», «включи игровой режим», но не вопрос «что такое английский»
            if "режим" in t or re.search(r"(хочу|буду|давай|займ[её]мся|заняться|позанимаемся|начн[её]м)", t):
                return ("builtin", key)
    return None


# ---------------------------------------------------------------- исполнение (синхронно, в потоке)

def _vscode_has_claude() -> bool | None:
    import agent
    exe = agent.vscode_exe()
    if not exe:
        return None
    cli = Path(exe).parent / "bin" / "code.cmd"
    try:
        out = subprocess.run([str(cli) if cli.exists() else "code", "--list-extensions"], capture_output=True,
                             text=True, timeout=20, creationflags=CREATE_NO_WINDOW).stdout.lower()
        return "anthropic.claude-code" in out or "claude" in out
    except Exception:
        return None


def run_builtin(key: str) -> dict:
    """Выполнить встроенный режим. Возвращает {"reply", "steps", "ui"}."""
    import context
    import dashboard
    import planner
    import tools
    steps, notes = [], []
    ui = {"mode": key}

    def do(name, args):
        r = tools.run(name, args)
        steps.append(r.step or name)
        return r

    if key == "home":
        import asyncio
        try:
            w = asyncio.run(dashboard.weather())
        except Exception:
            w = None
        reply = dashboard.greeting(w)
        left = [i["text"] for i in planner.plan() if not i["done"]]
        if left:
            reply += f" В плане на сегодня: {', '.join(left[:3])}" + ("…" if len(left) > 3 else "") + "."
        tips = context.advice()
        if tips:
            reply += " " + tips[0]
        ui["show_hud"] = True
        return {"reply": reply, "steps": steps, "ui": ui}

    if key in ("work", "programming"):
        planner.note_vscode_titles()
        proj = planner.project_for("last")
        open_now = {v["project"].lower() for v in context.vscode_projects()}
        if proj and proj["name"].lower() in open_now:
            r = do("focus_window", {"name": "VS Code"})
            notes.append(f"Проект «{proj['name']}» уже открыт в VS Code — переключил на него.")
        elif proj and Path(proj["path"]).exists():
            r = do("open_in_vscode", {"folder": proj["path"]})
            notes.append(f"Открыл последний проект «{proj['name']}» в VS Code." if r.ok is not False
                         else f"Не получилось открыть «{proj['name']}»: {r.text}.")
            if r.ok is not False:
                planner.note_project(proj["path"], "mode")
        else:
            r = do("open_app", {"name": "vs code"})
            notes.append("Открыл VS Code. Какой проект открыть? Скажи название — запомню его." if r.ok is not False
                         else "VS Code не открылся.")
        has = _vscode_has_claude()
        if has is False:
            notes.append("Расширения Claude Code в VS Code нет — его можно поставить из Marketplace.")
        hi = "Начинаем." if key == "work" else "Режим программирования."
        return {"reply": f"[calm] {hi} " + " ".join(notes), "steps": steps, "ui": ui}

    if key == "english":
        url = (config.get("ENGLISH_URL") or "").strip()
        if not url:
            return {"reply": "[curious] Где занимаемся английским? Скажи, например: «для английского открывай "
                             "duolingo.com» — запомню и в следующий раз открою сразу.", "steps": steps, "ui": ui}
        r = do("open_url", {"url": url})
        notes.append(f"Открыл {url}." if r.ok is not False else f"Не открылся {url}.")
        b = (config.get("ENGLISH_BRIGHTNESS") or "").strip()
        if b.isdigit():
            ok = set_brightness(int(b))
            steps.append(f"🔆 Яркость {b}%" + (" ✔\n" if ok else " — экран не поддерживает\n"))
        left = [i["text"] for i in planner.plan() if not i["done"] and re.search(r"англ|english", i["text"], re.I)]
        if left:
            notes.append(f"По плану: {left[0]}.")
        return {"reply": "[calm] Английский. " + " ".join(notes), "steps": steps, "ui": ui}

    if key == "focus":
        left = [i["text"] for i in planner.plan() if not i["done"]]
        ui["task"] = left[0] if left else ""
        reply = "[calm] Режим фокуса: панель упрощена" + (f", текущая задача — «{left[0]}»." if left else ".")
        reply += (" Уведомления Windows сам не отключаю — скажи «открой не беспокоить», и я открою эту настройку.")
        return {"reply": reply, "steps": steps, "ui": ui}

    if key == "gaming":
        procs = [p for p in dashboard.processes(10) if p["app"] not in ("сам Альтрон", "мой мозг (Ollama)", "Steam")
                 and p["ram_mb"] > 300]
        s = dashboard.system()
        g = s.get("gpu")
        reply = f"[calm] Игровой режим. Процессор {s['cpu']:.0f}%, память {s['ram_pct']:.0f}%"
        reply += f", видеокарта {g['util']}% и {g['temp']}°." if g else "."
        if procs:
            reply += (" В фоне тяжелее всего: " + ", ".join(f"{p['app']} ({p['ram_mb'] / 1024:.1f} ГБ)" for p in procs[:3])
                      + ". Скажи «закрой …», если что-то из этого не нужно — закрою после подтверждения.")
        ui["candidates"] = procs[:5]
        return {"reply": reply, "steps": steps, "ui": ui}

    if key == "movie":
        app = (config.get("MOVIE_APP") or "").strip()
        if not app:
            vlc = shutil.which("vlc") or next((str(p) for p in (Path("C:/Program Files/VideoLAN/VLC/vlc.exe"),
                                                                Path("C:/Program Files (x86)/VideoLAN/VLC/vlc.exe")) if p.exists()), "")
            app = vlc or "youtube"
        if app.startswith("http") or app == "youtube":
            r = do("open_url", {"url": "https://www.youtube.com" if app == "youtube" else app})
        else:
            r = do("open_app", {"name": app})
        label = Path(app).stem if Path(app).suffix else app
        reply = "[calm] Режим кино: панель приглушена, " + (f"открыл {label}." if r.ok is not False
                                                             else "плеер открыть не вышло.")
        return {"reply": reply, "steps": steps, "ui": ui}

    return {"reply": "Не знаю такого режима.", "steps": steps, "ui": ui}


def set_brightness(level: int) -> bool:
    """Яркость встроенного экрана ноутбука (WMI). Внешние мониторы так не меняются."""
    level = max(5, min(100, int(level)))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)."
                            f"WmiSetBrightness(1,{level})"], capture_output=True, timeout=10,
                           creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


ENGLISH_SET_RE = re.compile(r"для английского (открывай|используй|запускай)\s+(\S+)", re.I)
MOVIE_SET_RE = re.compile(r"для кино (открывай|используй|запускай)\s+(.+)$", re.I)


def settings_command(text: str):
    """«для английского открывай duolingo.com» → запомнить платформу."""
    t = (text or "").strip(" .!?")
    m = ENGLISH_SET_RE.search(t)
    if m:
        url = m.group(2).strip(" .,")
        config.update({"ENGLISH_URL": url})
        return f"[calm] Запомнил: для английского — {url}."
    m = MOVIE_SET_RE.search(t)
    if m:
        config.update({"MOVIE_APP": m.group(2).strip(" .,")})
        return f"[calm] Запомнил: для кино — {m.group(2).strip(' .,')}."
    return None
