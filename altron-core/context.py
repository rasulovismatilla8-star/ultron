"""Осведомлённость Альтрона о рабочем пространстве: окна, проект, процессы, состояние ПК.

Принципы (так решил владелец):
- данные собираются ТОЛЬКО в момент запроса (вопрос, задача или раз в 5 минут — проверка батареи/диска);
- ничего не пишется на диск и не отправляется в интернет;
- экран здесь не снимается — для этого есть screen.py, и только по явной просьбе.
"""
import ctypes
import ctypes.wintypes as wt
import logging
import os
import re
import time

log = logging.getLogger("altron.context")

# процессы, которые не интересны собеседнику (системные окна, оболочка, сам Альтрон)
SKIP_PROC = {"explorer.exe", "textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe",
             "startmenuexperiencehost.exe", "lockapp.exe",
             "msedgewebview2.exe", "pythonw.exe", "python.exe", "nvidia overlay.exe", "widgets.exe",
             "gamebar.exe", "peopleapp.exe", "searchapp.exe", "runtimebroker.exe"}
SKIP_TITLES = {"", "program manager", "default ime", "msctfime ui", "ultron", "windows input experience"}

FRIENDLY = {
    "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "browser.exe": "Яндекс Браузер",
    "opera.exe": "Opera", "code.exe": "VS Code", "cursor.exe": "Cursor", "telegram.exe": "Telegram",
    "discord.exe": "Discord", "steam.exe": "Steam", "spotify.exe": "Spotify", "winword.exe": "Word",
    "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "notepad.exe": "Блокнот", "zoom.exe": "Zoom",
    "obs64.exe": "OBS", "windowsterminal.exe": "Терминал", "cmd.exe": "Командная строка",
    "powershell.exe": "PowerShell", "whatsapp.exe": "WhatsApp", "capcut.exe": "CapCut",
    "calculatorapp.exe": "Калькулятор", "mspaint.exe": "Paint", "githubdesktop.exe": "GitHub Desktop",
    "ollama app.exe": "Ollama", "taskmgr.exe": "Диспетчер задач", "pythonw.exe": "сам Альтрон",
    "ollama.exe": "мой мозг (Ollama)", "llama-server.exe": "мой мозг (Ollama)",
    "steamwebhelper.exe": "Steam", "msedgewebview2.exe": "встроенные окна Edge", "claude.exe": "Claude",
}
# служебные процессы Windows — в ответах про нагрузку не называем
SYSTEM_PROCS = {"system idle process", "idle", "system", "registry", "memory compression", "memcompression",
                "audiodg.exe", "dwm.exe", "csrss.exe", "svchost.exe", "lsass.exe", "services.exe", "wininit.exe",
                "smss.exe", "fontdrvhost.exe", "winlogon.exe", "secure system", "vmmem", "vmmemwsl"}


# ---------------------------------------------------------------- окна

def _proc_name(pid: int) -> str:
    try:
        import psutil
        return psutil.Process(pid).name()
    except Exception:
        return ""


def windows() -> list:
    """Видимые окна верхнего уровня: [{"title", "proc", "app", "hwnd", "active", "minimized"}]."""
    user32 = ctypes.windll.user32
    fg = user32.GetForegroundWindow()
    out = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # 4 = GW_OWNER: не диалоги-«дети»
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if title.lower() in SKIP_TITLES:
            return True
        # «спрятанные» окна UWP (cloaked) не показываем
        cloaked = ctypes.c_int(0)
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        except Exception:
            pass
        if cloaked.value:
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc = _proc_name(pid.value)
        if proc.lower() in SKIP_PROC:
            return True
        # приложения из Microsoft Store (Калькулятор, Параметры) живут в окне-рамке ApplicationFrameHost
        app = title if proc.lower() == "applicationframehost.exe" else FRIENDLY.get(proc.lower(), proc.rsplit(".", 1)[0])
        out.append({"title": title, "proc": proc, "app": app,
                    "hwnd": int(hwnd), "active": hwnd == fg, "minimized": bool(user32.IsIconic(hwnd))})
        return True

    user32.EnumWindows(cb, 0)
    return out


def active_window():
    return next((w for w in windows() if w["active"]), None)


def vscode_projects(wins: list | None = None) -> list:
    """Проекты, открытые в VS Code / Cursor: из заголовка «файл - папка - Visual Studio Code»."""
    res = []
    for w in wins if wins is not None else windows():
        if w["proc"].lower() not in ("code.exe", "cursor.exe"):
            continue
        parts = [p.strip() for p in re.split(r"\s[-—]\s", w["title"]) if p.strip()]
        parts = [p for p in parts if not re.search(r"visual studio code|cursor|\[администратор\]|\[administrator\]", p, re.I)]
        if not parts:
            continue
        folder = parts[-1].lstrip("●").strip()
        file = parts[0].lstrip("●").strip() if len(parts) > 1 else ""
        res.append({"project": folder, "file": file, "unsaved": w["title"].lstrip().startswith("●"),
                    "active": w["active"]})
    return res


def browser_tabs(wins: list | None = None) -> list:
    """Активная вкладка каждого окна браузера (заголовок окна = заголовок вкладки)."""
    out = []
    for w in wins if wins is not None else windows():
        if w["proc"].lower() in ("chrome.exe", "msedge.exe", "firefox.exe", "browser.exe", "opera.exe"):
            title = re.sub(r"\s[-—]\s(Google Chrome|Microsoft​? Edge|Mozilla Firefox|Яндекс Браузер|Opera).*$", "",
                           w["title"])
            title = re.sub(r"\s(и ещё|and) \d+ (страниц\w*|вклад\w*|pages?).*$", "", title)
            out.append({"app": w["app"], "tab": title})
    return out


# ---------------------------------------------------------------- состояние ПК

_cpu_primed = [0.0]


def _cpu_now(psutil) -> float:
    """Загрузка ЦП без ожидания: замер с прошлого вызова. Первый раз — короткий замер 0,1 с."""
    if time.time() - _cpu_primed[0] > 60:
        _cpu_primed[0] = time.time()
        return psutil.cpu_percent(interval=0.1)
    _cpu_primed[0] = time.time()
    return psutil.cpu_percent(interval=None)


def pc_state() -> dict:
    import psutil
    st = {"cpu": _cpu_now(psutil)}
    vm = psutil.virtual_memory()
    st["ram_used"], st["ram_total"], st["ram_pct"] = vm.used, vm.total, vm.percent
    try:
        du = psutil.disk_usage(os.getenv("SystemDrive", "C:") + "\\")
        st["disk_free"], st["disk_total"] = du.free, du.total
    except Exception:
        pass
    try:
        b = psutil.sensors_battery()
        if b:
            st["battery"], st["plugged"] = round(b.percent), bool(b.power_plugged)
    except Exception:
        pass
    st["uptime_h"] = round((time.time() - psutil.boot_time()) / 3600, 1)
    return st


def top_processes(n: int = 5) -> list:
    """Самые «тяжёлые» программы (процессы с одинаковым именем складываются: у Chrome их десятки)."""
    import psutil
    procs = list(psutil.process_iter(["name", "memory_info"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(0.4)
    agg = {}
    ncpu = psutil.cpu_count() or 1
    for p in procs:
        try:
            name = p.info["name"] or "?"
            if name.lower() in SYSTEM_PROCS:
                continue
            a = agg.setdefault(name, {"name": name, "app": FRIENDLY.get(name.lower(), name.rsplit(".", 1)[0]),
                                      "cpu": 0.0, "ram": 0, "count": 0})
            a["cpu"] += p.cpu_percent(None) / ncpu
            a["ram"] += p.info["memory_info"].rss if p.info["memory_info"] else 0
            a["count"] += 1
        except Exception:
            continue
    items = list(agg.values())
    by_ram = sorted(items, key=lambda x: -x["ram"])[:n]
    by_cpu = sorted(items, key=lambda x: -x["cpu"])[:n]
    return {"ram": by_ram, "cpu": by_cpu}


def gb(n: float) -> str:
    v = n / 1024 ** 3
    return f"{v:.1f} ГБ".replace(".0 ", " ") if v < 10 else f"{v:.0f} ГБ"


# ---------------------------------------------------------------- для модели и для ответа голосом

def snapshot(include_procs: bool = False) -> dict:
    wins = windows()
    snap = {"windows": wins, "active": next((w for w in wins if w["active"]), None),
            "vscode": vscode_projects(wins), "tabs": browser_tabs(wins), "pc": pc_state()}
    if include_procs:
        snap["procs"] = top_processes()
    return snap


def snapshot_text(snap: dict | None = None) -> str:
    """Короткая сводка для нейросети (OBSERVE)."""
    s = snap or snapshot()
    lines = []
    if s["active"]:
        lines.append(f"Активное окно: {s['active']['app']} — «{s['active']['title'][:90]}»")
    apps = []
    for w in s["windows"]:
        if w["app"] not in apps:
            apps.append(w["app"])
    if apps:
        lines.append("Открытые программы: " + ", ".join(apps[:15]))
    for v in s["vscode"]:
        lines.append(f"VS Code: проект «{v['project']}»" + (f", файл {v['file']}" if v["file"] else "") +
                     (" (есть несохранённое)" if v["unsaved"] else ""))
    for t in s["tabs"][:4]:
        lines.append(f"{t['app']}: вкладка «{t['tab'][:80]}»")
    pc = s["pc"]
    line = f"ПК: процессор {pc['cpu']:.0f}%, память {pc['ram_pct']:.0f}% ({gb(pc['ram_used'])} из {gb(pc['ram_total'])})"
    if "disk_free" in pc:
        line += f", свободно на диске {gb(pc['disk_free'])}"
    if "battery" in pc:
        line += f", батарея {pc['battery']}%" + (" (заряжается)" if pc["plugged"] else "")
    lines.append(line)
    if s.get("procs"):
        lines.append("Больше всего памяти: " + ", ".join(f"{p['app']} {gb(p['ram'])}" for p in s["procs"]["ram"][:4]))
    return "\n".join(lines)


def describe_open() -> str:
    """«Что у меня открыто?» — коротко, для голоса."""
    s = snapshot()
    apps = []
    for w in s["windows"]:
        if w["app"] not in apps:
            apps.append(w["app"])
    if not apps:
        return "Открытых окон нет — только рабочий стол."
    parts = [f"Открыто: {', '.join(apps[:8])}" + (f" и ещё {len(apps) - 8}" if len(apps) > 8 else "") + "."]
    if s["active"]:
        parts.append(f"Сейчас перед тобой {s['active']['app']}.")
    for v in s["vscode"][:2]:
        parts.append(f"В VS Code проект «{v['project']}»" + (", есть несохранённые изменения." if v["unsaved"] else "."))
    return " ".join(parts)


def describe_project() -> str:
    pr = vscode_projects()
    if not pr:
        return "VS Code сейчас не открыт, так что проекта я не вижу."
    act = next((p for p in pr if p["active"]), pr[0])
    s = f"Ты в проекте «{act['project']}»" + (f", открыт файл {act['file'].rstrip('…. ')}" if act["file"] else "") + "."
    if act["unsaved"]:
        s += " Есть несохранённые изменения."
    others = [p["project"] for p in pr if p is not act]
    if others:
        s += " Ещё открыто: " + ", ".join(others) + "."
    return s


def describe_pc() -> str:
    """«Как там компьютер?» — состояние и, если есть, что стоит сделать (инициатива)."""
    pc = pc_state()
    procs = top_processes(3)
    s = f"Процессор загружен на {pc['cpu']:.0f}%, память — на {pc['ram_pct']:.0f}% ({gb(pc['ram_used'])} из {gb(pc['ram_total'])})."
    if "disk_free" in pc:
        s += f" На системном диске свободно {gb(pc['disk_free'])}."
    if "battery" in pc:
        s += f" Батарея {pc['battery']}%" + (", на зарядке." if pc["plugged"] else ".")
    tips = advice(pc, procs)
    heavy = procs["ram"][0] if procs["ram"] else None
    if heavy and not any("Больше всех ест" in x for x in tips):
        s += f" Больше всего памяти занимает {heavy['app']} — {gb(heavy['ram'])}."
    if tips:
        s += " " + " ".join(tips[:2])
    return s


def describe_load() -> str:
    """«Что грузит компьютер?»"""
    procs = top_processes(4)
    cpu = [p for p in procs["cpu"] if p["cpu"] >= 1]
    s = ""
    if cpu:
        s += "Процессор сейчас больше всего грузят: " + ", ".join(f"{p['app']} ({p['cpu']:.0f}%)" for p in cpu[:3]) + ". "
    else:
        s += "Процессор почти свободен. "
    s += "Память: " + ", ".join(f"{p['app']} — {gb(p['ram'])}" for p in procs["ram"][:3]) + "."
    return s


def advice(pc: dict | None = None, procs: dict | None = None) -> list:
    """Полезные замечания (инициатива), если для них есть реальный повод."""
    pc = pc or pc_state()
    out = []
    if pc.get("battery") is not None and not pc.get("plugged") and pc["battery"] <= 20:
        out.append(f"Батарея {pc['battery']}% — стоит подключить зарядку.")
    if pc.get("disk_free") is not None and pc["disk_free"] < 10 * 1024 ** 3:
        out.append(f"На системном диске осталось {gb(pc['disk_free'])} — можно почистить Загрузки или корзину.")
    if pc.get("ram_pct", 0) >= 93:
        heavy = (procs or top_processes(1))["ram"][:1]
        who = f" Больше всех ест {heavy[0]['app']} ({gb(heavy[0]['ram'])})." if heavy else ""
        out.append(f"Память почти закончилась ({pc['ram_pct']:.0f}%), отсюда могут быть тормоза.{who}")
    return out


# ---------------------------------------------------------------- вопросы о рабочем пространстве (без нейросети)

OPEN_RE = re.compile(r"(что (у меня )?(сейчас )?(открыто|запущено)|какие (у меня )?(окна|программы|приложения) "
                     r"(открыты|запущены|открыто)|что (я сейчас )?открыл)", re.I)
PROJECT_RE = re.compile(r"(в каком (я )?проекте|какой (у меня )?проект (открыт|сейчас)|над чем я (сейчас )?работаю|"
                        r"какой проект (в|во) (vs ?code|вс ?код|вскод))", re.I)
PC_RE = re.compile(r"(как (там )?(мой )?(компьютер|комп|пк|ноутбук|ноут|система)\b|состояни\w+ (компьютера|пк|системы|ноутбука)|"
                   r"сколько (свободно(й)? )?(памяти|места|оперативки)|заряд батаре\w+|сколько (осталось )?заряда|"
                   r"(проверь|глянь|посмотри)\w* (компьютер|комп|пк|систему))", re.I)
LOAD_RE = re.compile(r"(что (так )?(грузит|тормозит|нагружает|жр[её]т|ест) (компьютер|комп|пк|процессор|память|систему)|"
                     r"почему (компьютер|комп|пк|ноут\w*) (тормозит|тупит|лагает|шумит|греется)|"
                     r"какие процессы|что больше всего (грузит|ест))", re.I)


# вопросы именно про оперативную память: «посмотри на память», «чем забита оперативка», «насколько заполнена ОЗУ»
MEM_RE = re.compile(r"(оперативн\w*|оперативк\w*|\bозу\b|\bram\b|\bпамят\w*\s+(компьютер|пк|ноут|в\s+мо)|"
                    r"(посмотри|глянь|проверь|покажи|скажи|расскажи)\w*\s+(на\s+|про\s+)?(мою\s+|свою\s+)?памят\w*$|"
                    r"(чем|кем|что)\s+(\w+\s+){0,2}(занята|забита|заполнена|занято)\s+памят|"
                    r"памят\w*\s+(\w+\s+){0,2}(занята|забита|заполнена|кончил|закончил))", re.I)


def describe_memory() -> str:
    """«Чем занята память?» — сколько занято и кто больше всех (+ совет, если есть)."""
    import psutil
    vm = psutil.virtual_memory()
    procs = top_processes(5)
    s = (f"Оперативная память занята на {vm.percent:.0f}%: {gb(vm.used)} из {gb(vm.total)}, "
         f"свободно {gb(vm.available)}. ")
    s += "Больше всего занимают: " + ", ".join(f"{p['app']} — {gb(p['ram'])}" for p in procs["ram"][:4]) + "."
    if vm.percent >= 85:
        s += (" Если нужно освободить: закрой лишние окна VS Code, вкладки браузера и фоновые программы вроде Steam. "
              "Мой мозг (Ollama) держит большой резерв и сам выгружается через 2 часа тишины.")
    return s


def answer(text: str):
    """Ответ на вопрос о рабочем пространстве или None."""
    t = (text or "").lower().replace("ё", "е").strip(" .!?")
    try:
        if MEM_RE.search(t):
            return describe_memory()
        if LOAD_RE.search(t):
            return describe_load()
        if PROJECT_RE.search(t):
            return describe_project()
        if OPEN_RE.search(t):
            return describe_open()
        if PC_RE.search(t):
            return describe_pc()
    except Exception as e:
        log.exception("context answer failed")
        return f"Не получилось посмотреть состояние системы: {e}"
    return None


# ---------------------------------------------------------------- короткая обстановка для обычного разговора

_brief = {"ts": 0.0, "text": ""}


def brief() -> str:
    """Что сейчас на экране и в работе (кеш 15 с, без замера процессора) — чтобы мозг понимал «это», «тут»."""
    import time
    if time.time() - _brief["ts"] < 15:
        return _brief["text"]
    lines = []
    try:
        wins = windows()
        act = next((w for w in wins if w["active"]), None)
        if act:
            lines.append(f"Активное окно: {act['app']} — «{act['title'][:90]}»")
        apps = []
        for w in wins:
            if w["app"] not in apps:
                apps.append(w["app"])
        if apps:
            lines.append("Открыто: " + ", ".join(apps[:12]))
        for v in vscode_projects(wins)[:2]:
            lines.append(f"В VS Code проект «{v['project']}»" + (f", файл {v['file']}" if v["file"] else ""))
        for t in browser_tabs(wins)[:3]:
            lines.append(f"{t['app']}: вкладка «{t['tab'][:70]}»")
    except Exception:
        pass
    _brief.update(ts=time.time(), text="\n".join(lines))
    return _brief["text"]
