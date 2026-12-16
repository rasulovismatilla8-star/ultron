"""Агент-программист Альтрона: сам пишет файлы с кодом в своей папке, по команде запускает и исправляет.

Правила безопасности (так решил владелец):
- работает ТОЛЬКО в папке проектов (по умолчанию папка пользователя, без служебных папок и самого Ультрона);
- создаёт и меняет файлы сам; инструмента «удалить» нет вообще;
- запускает код ТОЛЬКО если в просьбе есть «запусти / выполни / протестируй / проверь, как работает»;
- открывает проект в VS Code по просьбе.
Каждый шаг виден в чате.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

import config
import emotion
import llm
import memory
import persona

log = logging.getLogger("altron.agent")

MAX_STEPS = 12
LAST_FILE = config.DATA / "agent_last_project.txt"   # служебное — не в рабочей папке пользователя
AGENT_THINK = os.getenv("ULTRON_AGENT_THINK", "1") == "1"
RUN_TIMEOUT = 40

AGENT_RE = re.compile(
    r"((созда|сделай|напиши|сохрани|запиши|начни|сверстай|собери|разработай)\w*\s+([\w-]+\s+){0,4}[\w-]*"
    r"(проект|программ|приложени|скрипт|бот|сайт|лендинг|страниц|игр)\w*"
    r"|(поставь|положи|вставь|запиши|сохрани|перенеси|добавь|закинь)\w*\s+.{0,80}(туда|в vs ?code|в вс ?код|в вскод|в ws|в проект|в папк)"
    r"|(созда|сделай|напиши)\w*\s+.{0,40}\b(html|css|javascript)\b"
    r"|(покажи|открой|запусти)\w*\s+(\w+\s+){0,2}(сайт|страниц)\w*|лайв ?сервер|live ?server"
    r"|(сохрани|запиши)\w*\s+(\w+\s+){0,3}(код|в файл|файл)"
    r"|(запусти|выполни|протестируй|протестировать|прогони)\w*\s+(\w+\s+){0,2}(код|скрипт|программ|проект|файл|его|это|тест)"
    r"|(открой|покажи)\w*\s+(\w+\s+){0,3}(в vs ?code|в вс ?код|в вскод|в визуал студио|проект\w*|папк\w* (ультрона|альтрона))"
    r"|(исправь|доработай|измени|добавь|улучши|перепиши)\w*\s+(\w+\s+){0,5}(в проект|в файл|в скрипт|в программ|проект|файл|скрипт)"
    r"|\bагент\w*|в (своей|твоей) папке|папк\w* (ультрона|альтрона))", re.I)
RUN_RE = re.compile(r"(запусти|запустить|выполни|протестируй|протестировать|прогони|проверь,? (как )?(он |она |оно )?работает|"
                    r"проверь (его|её|код|скрипт|программу) в деле|\brun\b)", re.I)


CREATE_RE = re.compile(r"(созда|сделай|напиши|сохрани|запиши|исправь|доработай|измени|добавь|улучши|перепиши)", re.I)


SHOW_RE = re.compile(r"(покажи|запусти|открой\w*\s+(\w+\s+)?в браузер|лайв ?сервер|live ?server|посмотреть)", re.I)


STUB_RE = re.compile(r"(добавь(те)? (ещё|еще|остальн)|todo\b|и так далее|остальные (пиццы|товары|элементы|пункты)|"
                     r"<!--[^>]{0,80}(добав|друг\w* \d|остальн|аналогичн|по аналогии|ещё|еще|more|other|similar)[^>]{0,80}-->|"
                     r"//[^\n]{0,60}(добавь|остальн|аналогичн|по аналогии)|"
                     r"<!--\s*\.\.\.|//\s*\.\.\.|#\s*\.\.\.|\.\.\.\s*(ещё|еще|остальн)|ещё \d+ (пицц|товар|элемент|карточ))",
                     re.I)


def _has_stub(rel: str) -> bool:
    try:
        return bool(STUB_RE.search(_safe(rel).read_text(encoding="utf-8", errors="replace")))
    except Exception:
        return False


def check_web(project: str) -> list:
    """Проблемы сайта, найденные без запуска: несуществующие id, неподключённые style.css/script.js."""
    try:
        root = _safe(project)
    except PermissionError:
        return []
    html_f = root / "index.html"
    if not html_f.is_file():
        return []
    html = html_f.read_text(encoding="utf-8", errors="replace")
    problems = []
    ids = set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", html))
    for js in root.glob("*.js"):
        code = js.read_text(encoding="utf-8", errors="replace")
        # элементы, созданные самим скриптом (createElement + id), не считаем
        made = set(re.findall(r"""\.id\s*=\s*["'`]([^"'`]+)["'`]""", code))
        used = set(re.findall(r"""getElementById\(\s*["']([^"']+)["']\s*\)""", code))
        used |= set(re.findall(r"""querySelector(?:All)?\(\s*["']#([\w-]+)["']""", code))
        for i in sorted(used - ids - made):
            problems.append(f"в {js.name} используется элемент id=\"{i}\", а в index.html его нет")
        if js.name not in html:
            problems.append(f"index.html не подключает {js.name} (нужен <script src=\"{js.name}\">)")
    for css in root.glob("*.css"):
        if css.name not in html:
            problems.append(f"index.html не подключает {css.name} (нужен <link rel=\"stylesheet\" href=\"{css.name}\">)")
    return problems


NEW_PROJECT_RE = re.compile(r"(нов\w* (проект|сайт|программ|приложени|бот|скрипт|игр)|"
                            r"(созда|сделай|разработай|сверстай)\w*\s+(мне\s+)?([\w-]+\s+){0,3}[\w-]*"
                            r"(проект|сайт|лендинг|программ|приложени|бот|скрипт|игр))", re.I)


def wants_agent(text: str) -> bool:
    return bool(AGENT_RE.search(text or ""))


# просьба именно ПИСАТЬ/МЕНЯТЬ код (а не открыть проект или настроить рабочее место)
CODE_WORK_RE = re.compile(
    r"(созда|напиши|написать|сверстай|разработай|запрограммируй|исправь|доработай|измени|добавь|улучши|перепиши|"
    r"допиши|сохрани|запиши|запусти|выполни|протестируй)\w*\s+(\w+\s+){0,5}"
    r"(код|файл|скрипт|программ|сайт|страниц|лендинг|функци|класс|бот|игр|приложени|проект|html|css|javascript)", re.I)


def wants_code_work(text: str) -> bool:
    return bool(CODE_WORK_RE.search(text or ""))


def workspace() -> Path:
    """Папка проектов: по умолчанию папка пользователя (C:\\Users\\<имя>) — там его локальное портфолио,
    каждый новый проект — отдельная папка рядом с остальными. Настройка PROJECTS_DIR меняет место."""
    d = Path(config.get("PROJECTS_DIR") or config.get("AGENT_DIR") or Path.home())
    d.mkdir(parents=True, exist_ok=True)
    return d


# в папке пользователя есть не только проекты: системные папки и сам Ультрон агенту трогать нельзя
PROTECTED = {"appdata", "application data", "local settings", "ntuser.dat", "ultron", "onedrive", "contacts",
             "favorites", "links", "searches", "saved games", "главное меню", "шаблоны", "мои документы",
             "start menu", "templates", "cookies", "recent", "sendto", "nethood", "printhood", "my documents"}


def _safe(path: str) -> Path:
    """Путь внутри папки проектов; всё, что ведёт наружу или в служебные папки, отклоняется."""
    root = workspace().resolve()
    rel = (path or ".").strip().replace("\\", "/").lstrip("/")
    # нейросеть иногда пишет путь от имени самой папки: «user/проект/main.py» — это то же самое
    if rel.lower().startswith(root.name.lower() + "/"):
        rel = rel[len(root.name) + 1:]
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise PermissionError(f"путь вне папки проектов запрещён: {path}")
    if p != root:
        top = p.relative_to(root).parts[0]
        if top.lower() in PROTECTED or top.startswith("."):
            raise PermissionError(f"папка «{top}» служебная — сюда проекты не пишу: {path}")
    return p


def _rel(p: Path) -> str:
    return str(p.relative_to(workspace().resolve())).replace("\\", "/") or "."


def python_exe() -> str:
    cands = [Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312" / "python.exe",
             shutil.which("py"), shutil.which("python")]
    for c in cands:
        if c and Path(c).exists() and "venv" not in str(c).lower() and "ALTRON" not in str(c):
            return str(c)
    return "python"


def vscode_exe() -> str | None:
    cands = [Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe",
             Path(os.getenv("ProgramFiles", "C:/Program Files")) / "Microsoft VS Code" / "Code.exe"]
    for c in cands:
        if c.exists():
            return str(c)
    return shutil.which("code")


# ---------------------------------------------------------------- инструменты

def t_list_files(path: str = ".") -> str:
    p = _safe(path)
    if not p.exists():
        return f"папки {path} нет"
    items = []
    for f in sorted(p.rglob("*")):
        if any(part.startswith((".", "__pycache__", "venv", "node_modules")) for part in f.relative_to(p).parts):
            continue
        if f.is_file():
            items.append(f"{_rel(f)}  ({f.stat().st_size} байт)")
        if len(items) >= 80:
            items.append("…")
            break
    return "\n".join(items) or "(пусто)"


def t_read_file(path: str) -> str:
    p = _safe(path)
    if not p.is_file():
        return f"файла {path} нет"
    text = p.read_text(encoding="utf-8", errors="replace")
    return text if len(text) < 12000 else text[:12000] + "\n…(обрезано)"


def _unescape(content: str) -> str:
    """Нейросеть иногда передаёт переносы строк как символы «\\n» — тогда весь файл склеивается в одну строку."""
    if "\n" not in content and "\\n" in content:
        content = (content.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
                   .replace('\\"', '"').replace("\\'", "'"))
    return content


def _strip_fences(content: str) -> str:
    """Нейросеть иногда кладёт в файл markdown: ```python … ``` — в .py это синтаксическая ошибка."""
    t = content.strip("\n")
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = re.sub(r"\n?```\s*$", "", t)
        return t + "\n"
    return content


BACKUPS = config.DATA / "backups"
_write_policy = {"may_overwrite": True}     # задаёт run(): без просьбы что-то менять существующие файлы не трогаем


def _backup(p: Path):
    """Прежняя версия файла — в %APPDATA%\\ALTRON\\backups\\<время>\\… (перезапись всегда можно откатить)."""
    try:
        dst = BACKUPS / time.strftime("%Y%m%d-%H%M%S") / _rel(p)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        log.info("backup %s -> %s", _rel(p), dst)
    except Exception as e:
        log.warning("backup failed for %s: %s", p, e)


def t_write_file(path: str, content: str) -> str:
    content = _unescape(content)
    if not path.lower().endswith((".md", ".markdown")):
        content = _strip_fences(content)
    p = _safe(path)
    if p.parent == workspace().resolve():
        return ("запрещено: файлы не кладутся прямо в папку пользователя — создай папку проекта "
                "(например «snake-game/index.html»)")
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    if existed and not _write_policy["may_overwrite"]:
        return (f"запрещено: {_rel(p)} уже существует, а собеседник не просил его менять. "
                "Не перезаписывай существующие файлы — только читай их")
    if existed:
        _backup(p)
    p.write_text(content, encoding="utf-8")
    return f"{'обновлён' if existed else 'создан'} {_rel(p)} ({content.count(chr(10)) + 1} строк)"


def t_run_python(path: str, args: str = "", input: str = "") -> str:
    p = _safe(path)
    if not p.is_file():
        return f"файла {path} нет"
    t0 = time.time()
    try:
        r = subprocess.run([python_exe(), p.name, *args.split()], cwd=str(p.parent), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=RUN_TIMEOUT,
                           input=_unescape(input) if input else "", creationflags=0x08000000,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        out = (r.stdout or "")[-3000:]
        err = (r.stderr or "")[-3000:]
        return (f"код возврата {r.returncode}, {time.time() - t0:.1f} с\n"
                f"--- вывод ---\n{out or '(пусто)'}\n--- ошибки ---\n{err or '(нет)'}")
    except subprocess.TimeoutExpired:
        return f"программа не завершилась за {RUN_TIMEOUT} с (бесконечный цикл, ожидание ввода или окно) — остановлена"


def _vscode_admin_window() -> bool:
    """Открыт VS Code «от имени администратора»? Тогда Windows не даёт обычной программе открыть в нём папку."""
    try:
        import ctypes
        import ctypes.wintypes as wt
        if ctypes.windll.shell32.IsUserAnAdmin():
            return False                     # мы сами с правами администратора — всё откроется
        u, found = ctypes.windll.user32, []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        def cb(h, _l):
            if u.IsWindowVisible(h):
                n = u.GetWindowTextLengthW(h)
                b = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, b, n + 1)
                if "Visual Studio Code" in b.value and re.search(r"\[(Administrator|Администратор)\]", b.value):
                    found.append(b.value)
            return True
        u.EnumWindows(cb, 0)
        return bool(found)
    except Exception:
        return False


def t_open_in_vscode(path: str = ".") -> str:
    exe = vscode_exe()
    if not exe:
        return "VS Code не найден"
    if _vscode_admin_window():
        return ("не получилось: VS Code сейчас запущен от имени администратора, и Windows не даёт мне открыть в нём "
                "папку. Закрой VS Code (или запусти его обычным способом, не от администратора) — и скажи ещё раз")
    p = _safe(path)
    if not p.exists():
        return f"нет такого пути: {path}"
    folder, files = (p, []) if p.is_dir() else (p.parent, [p])
    if not files:   # открываем папку и сразу главный файл, чтобы код был перед глазами
        main = next((folder / n for n in ("index.html", "main.py", "app.py", "script.js") if (folder / n).is_file()), None)
        files = [main] if main else []
    # Служебные переменные VS Code (ELECTRON_RUN_AS_NODE и др.) превращают Code.exe в Node.js — он тогда
    # не открывает окно, а пытается «выполнить» папку. Запускаем с чистым окружением.
    env = {k: v for k, v in os.environ.items()
           if k.upper() != "ELECTRON_RUN_AS_NODE" and not k.upper().startswith(("VSCODE_", "ELECTRON_"))}
    subprocess.Popen([exe, str(folder), *map(str, files)], env=env,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"открыто в VS Code: {_rel(folder)}" + (f" ({files[0].name})" if files else "")


def t_open_in_browser(path: str) -> str:
    """Показать HTML-страницу в браузере (вместо Live Server)."""
    p = _safe(path)
    if p.is_dir():
        p = p / "index.html"
    if not p.is_file() or p.suffix.lower() not in (".html", ".htm"):
        return f"нет HTML-файла {path}"
    os.startfile(str(p))
    return f"открыто в браузере: {_rel(p)}"


def _tool(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
TOOLS_BASE = [
    _tool("list_files", "Список файлов в папке проекта (путь относительно папки проектов).", {"path": S}, []),
    _tool("read_file", "Прочитать файл.", {"path": S}, ["path"]),
    _tool("write_file", "Создать или перезаписать файл целиком (полный текст файла).",
          {"path": S, "content": S}, ["path", "content"]),
    _tool("open_in_vscode", "Открыть папку проекта (и главный файл) в VS Code.", {"path": S}, []),
    _tool("open_in_browser", "Показать HTML-страницу (index.html проекта) в браузере.", {"path": S}, ["path"]),
]
TOOL_RUN = _tool("run_python", "Запустить Python-скрипт и получить вывод и ошибки. Если программа спрашивает "
                 "ввод с клавиатуры (input), передай тестовые ответы в параметре input — по одному на строку.",
                 {"path": S, "args": S, "input": S}, ["path"])
IMPL = {"list_files": t_list_files, "read_file": t_read_file, "write_file": t_write_file,
        "run_python": t_run_python, "open_in_vscode": t_open_in_vscode, "open_in_browser": t_open_in_browser}

AGENT_RULES = """РЕЖИМ АГЕНТА-ПРОГРАММИСТА. Ты работаешь в папке проектов собеседника (его локальное портфолио) на его компьютере и выполняешь
задачу сам, шаг за шагом, с помощью инструментов: list_files, read_file, write_file, open_in_vscode{run_tool}.
ПРАВИЛА:
- Новый проект делай в НОВОЙ отдельной папке с понятным английским именем строчными буквами через дефис, без пробелов (например: "snake-game/index.html", "telegram-bot/main.py") — так папка открывается в терминале и Live Server без кавычек. Чужие папки не трогай, если о них не просили.
  Если просят доработать — сначала посмотри файлы (list_files, read_file), потом меняй.
- Пиши полный, рабочий, аккуратный код с короткими комментариями по-русски. Только стандартная библиотека Python,
  если не попросили иначе. Если нужны сторонние пакеты — напиши файл requirements.txt.
- write_file перезаписывает файл целиком — всегда передавай полный текст.
- Если просят дописать CSS, JavaScript или что-то ещё к уже существующему проекту — клади файлы в папку
  ЭТОГО проекта (например pizza_shop/style.css) и подключи их в его index.html.
- САЙТ делай тремя файлами: index.html (подключает style.css и script.js), style.css, script.js. Красивое
  современное оформление. Картинки — только по ссылкам или эмодзи, без несуществующих файлов.
  Без type=module и fetch локальных файлов — сайт/игра должны открываться и через Live Server, и двойным щелчком.
  Игра на canvas сразу рисует стартовый экран, а не пустое поле.
- PYTHON-проект: точка входа main.py в корне папки (запуск: python main.py).
- В каждом новом проекте — README.md по-русски: как запустить в VS Code (Live Server или терминал).
  Чтобы показать сайт — open_in_browser("проект/index.html").
- НИКАКИХ заглушек: не пиши «добавь ещё…», «TODO», «и так далее», «…» — если просят 6 элементов, напиши все 6.
{run_rule}
- Не выдумывай результаты: говори только о том, что действительно сделал и что показали инструменты.
- Когда задача выполнена — ответь коротко (2–4 предложения, без кода): что сделал, какие файлы, как запустить.
  Код в итоговый ответ не вставляй — он в файлах. Вывод программы НЕ пересказывай и не приводи примеров
  вывода — настоящий вывод покажется автоматически."""
RUN_ALLOWED = """- Собеседник разрешил ЗАПУСК: после записи запусти скрипт (run_python). Если ошибка — прочитай её, исправь файл
  и запусти снова, пока не заработает (не больше 4 попыток). Если программа ждёт ввода (input) — при запуске
  ОБЯЗАТЕЛЬНО передай тестовые ответы в параметре input, по одному на строку, включая ответ для выхода из цикла
  (например "25\nn"). EOFError при запуске означает, что ты не передал input — передай, а код не ломай. Если вывод пустой, а должен быть — это тоже ошибка, исправь.
  Никогда не говори «работает», если последний запуск закончился ошибкой."""
RUN_DENIED = """- Запускать код тебе сейчас НЕЛЬЗЯ (собеседник не просил). Просто напиши файлы и в конце скажи,
  что можно сказать «запусти код», чтобы ты проверил его в деле."""


def _last_project_note() -> str:
    try:
        last = LAST_FILE.read_text(encoding="utf-8").strip()
        files = t_list_files(last)
        return (f"\nПоследний проект, с которым ты работал: {last}/ (если просят «запусти код» или «доработай» "
                f"без уточнения — это он). Его файлы:\n{files}")
    except Exception:
        return ""


async def _chat(model: str, messages: list, tools: list) -> dict:
    payload = {"model": model, "messages": messages, "tools": tools, "stream": False, "keep_alive": llm.keep_alive(),
               "think": AGENT_THINK, "options": {"num_ctx": 8192, "temperature": 0.3, "num_predict": 6000}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(420, connect=5)) as c:
        r = await llm.post_chat(c, payload)
        r.raise_for_status()
        return r.json()["message"]


def _step_line(name: str, args: dict, result: str) -> str:
    path = args.get("path") or "."
    if name == "write_file":
        return f"📝 {result}\n"
    if name == "run_python":
        ok = result.startswith("код возврата 0")
        first_err = next((ln for ln in reversed(result.split("--- ошибки ---")[-1].strip().splitlines())
                          if ln.strip() and ln.strip() != "(нет)"), "")
        return f"▶ Запустил {path}: " + ("работает ✔\n" if ok else f"ошибка ✖ {first_err[:160]}\n")
    if name == "read_file":
        return f"📖 Прочитал {path}\n"
    if name == "list_files":
        return f"📂 Посмотрел файлы в {path}\n"
    if name in ("open_in_vscode", "open_in_browser"):
        return f"🖥 {result}\n"
    return f"• {name}: {result[:120]}\n"


async def run(user_text: str):
    """Генератор: dict-события (status/meta) и строки текста для чата."""
    if not await llm.ensure_ollama() or not (model := await llm.pick_model()):
        yield "Мой локальный мозг сейчас недоступен — Ollama не запущена."
        return
    allow_run = bool(RUN_RE.search(user_text))
    _write_policy["may_overwrite"] = bool(CREATE_RE.search(user_text))   # «открой проект» ≠ «перепиши проект»
    tools = TOOLS_BASE + ([TOOL_RUN] if allow_run else [])
    root = workspace()
    yield {"brain": "agent", "model": model}
    yield {"step": f"🤖 Работаю в папке {root}\n"}
    p = persona.current()
    system = (p["character"] + "\n\n" +
              AGENT_RULES.replace("{run_tool}", ", run_python" if allow_run else "")
                         .replace("{run_rule}", RUN_ALLOWED if allow_run else RUN_DENIED) +
              _last_project_note() + f"\nСейчас: {llm.now_text()}.")
    msgs = [{"role": "system", "content": system}]
    msgs += memory.context_messages(persona.current_key())[-6:]
    msgs.append({"role": "user", "content": user_text})
    touched = []
    last_run = None          # (успешно?, первая строка ошибки) — чтобы ответ не мог соврать
    runs = 0                 # сколько раз код реально запускался
    wrote_since_run = False  # есть ли непроверенные изменения
    nudges = auto_runs = fix_nudges = stub_nudges = web_nudges = 0
    creating = bool(CREATE_RE.search(user_text))
    opened = {"vscode": False, "browser": False}
    new_project = bool(NEW_PROJECT_RE.search(user_text))
    try:
        last_proj = LAST_FILE.read_text(encoding="utf-8").strip() or None
        if last_proj and not _safe(last_proj).is_dir():
            last_proj = None
    except Exception:
        last_proj = None

    last_output = ""

    def note_run(result: str):
        nonlocal last_run, runs, wrote_since_run, last_output
        runs += 1
        wrote_since_run = False
        last_output = result.split("--- вывод ---")[-1].split("--- ошибки ---")[0].strip() if "--- вывод ---" in result else ""
        if result.startswith("код возврата"):
            ok = result.startswith("код возврата 0")
            err = next((ln for ln in reversed(result.split("--- ошибки ---")[-1].strip().splitlines())
                        if ln.strip() and ln.strip() != "(нет)"), "")
            last_run = (ok, err[:160])
        else:
            last_run = (False, result[:160])

    for step in range(MAX_STEPS):
        yield {"status": "Думаю…" if step == 0 else "Работаю над задачей…"}
        try:
            m = await _chat(model, msgs, tools)
        except Exception as e:
            log.exception("agent step failed")
            yield f"\nСбой агента: {str(e)[:160]}"
            return
        calls = m.get("tool_calls") or []
        msgs.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": calls, "_claude": m.get("_claude")})
        if not calls:
            # 1) просили создать, а он ничего не записал — требуем записать файлы
            def lines_of(t):
                try:
                    return sum(1 for ln in _safe(t).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
                except Exception:
                    return 0
            real_py = [t for t in dict.fromkeys(touched) if t.endswith(".py") and lines_of(t) >= 3]
            if creating and not real_py and nudges < 2:
                nudges += 1
                msgs.append({"role": "system", "content": "Ты ещё НЕ создал файл с кодом программы (пустые файлы "
                             "не считаются) — описание без файла ничего не стоит. Вызови write_file и запиши полный "
                             "код в основной файл, например main.py."})
                continue
            # 1а) сайт с ошибками, видными без запуска — требуем исправить
            web_projects = {t.split("/")[0] for t in touched if "/" in t and t.endswith((".html", ".js", ".css"))}
            web_problems = [pr for proj_ in sorted(web_projects) for pr in check_web(proj_)]
            if web_problems and web_nudges < 2:
                web_nudges += 1
                msgs.append({"role": "system", "content": "Проверка сайта нашла ошибки:\n- " + "\n- ".join(web_problems) +
                             "\nИсправь файлы через write_file (полный текст)."})
                continue
            # 1б) в файлах остались заглушки («добавь ещё 5 пицц», TODO) — требуем дописать полностью
            stubs = [t for t in dict.fromkeys(touched) if _has_stub(t)]
            if stubs and stub_nudges < 2:
                stub_nudges += 1
                msgs.append({"role": "system", "content": "В файлах " + ", ".join(stubs) + " остались заглушки "
                             "(«добавь ещё», TODO, «и так далее», «…»). Допиши ВСЁ полностью — каждый элемент целиком — "
                             "и перезапиши эти файлы через write_file."})
                continue
            # 2) запуск разрешён, а свежий код не проверен — запускаем сами и показываем ему результат
            py = (next((t for t in real_py if t.endswith("main.py")), None) or
                  (max(real_py, key=lines_of) if real_py else None))
            if allow_run and wrote_since_run and py and auto_runs < 3:
                auto_runs += 1
                code = (_safe(py).read_text(encoding="utf-8", errors="replace") if _safe(py).is_file() else "")
                demo = "\n".join(["5", "n", "q", "0"] * 3) if "input(" in code else ""
                result = t_run_python(py, input=demo)
                note_run(result)
                yield {"step": _step_line("run_python", {"path": py}, result)}
                msgs.append({"role": "system", "content": f"Система запустила {py}. Результат:\n{result}\n"
                             "Если есть ошибка или вывода нет, хотя должен быть, — исправь файл через write_file. "
                             "Если всё работает — дай короткий итоговый ответ."})
                continue
            # 2б) запуск упал — требуем исправить, а не сдаваться
            if allow_run and last_run and not last_run[0] and fix_nudges < 3:
                fix_nudges += 1
                msgs.append({"role": "system", "content": f"Последний запуск закончился ошибкой: {last_run[1]}. "
                             "Не заканчивай работу: прочитай файл, исправь причину через write_file и запусти снова "
                             "(если программа ждёт ввода — передай тестовые ответы в параметре input)."})
                continue
            # 3) итог — только по фактам
            final, _ = emotion.clean(m.get("content", "") or "Готово.")
            final = re.sub(r"```.*?```", "", final, flags=re.S).strip()
            final = "\n".join(ln for ln in final.splitlines()
                              if not re.match(r"\s*(Файлы:|Работаю в папке|Проверка запуском|Я его ещё не запускал)", ln)).strip()
            if not runs:   # не запускал — убираем выдуманное «запущен и работает»
                final = " ".join(s for s in re.split(r"(?<=[.!?])\s+", final)
                                 if not re.search(r"запущ|запустил|работает корректно|успешно (выполн|работа)|"
                                                  r"вывод будет|пример вывода", s, re.I)).strip()
            facts = []
            files = list(dict.fromkeys(touched))
            # упоминает файлы, которых нет? — значит, текст выдуман: оставляем только проверенные факты
            mentioned = set(re.findall(r"[\w./-]+\.(?:py|txt|json|md|html|js|css)\b", final))
            ghost = [f for f in mentioned if not any(t.endswith(f.strip("./")) for t in files)
                     and not (root / f).exists() and not any((root / t).parent.joinpath(f).exists() for t in files)]
            if ghost:
                log.info("agent final text mentions missing files %s — dropped", ghost)
                final = ""
            if files:
                facts.append("Файлы: " + ", ".join(files) + f" (папка {root}).")
            if last_run:
                if last_run[0] and last_output and last_output != "(пусто)":
                    out_lines = last_output.splitlines()
                    shown = "\n".join(out_lines[:8]) + ("\n…" if len(out_lines) > 8 else "")
                    facts.append("Вывод программы (настоящий):\n" + shown[:600])
                facts.append("Проверка запуском: работает ✔" if last_run[0] else
                             f"⚠ Последний запуск закончился ошибкой: {last_run[1] or 'см. выше'}. "
                             "Скажи «исправь и запусти» — продолжу.")
            elif files and not allow_run and any(f.endswith(".py") for f in files):
                facts.append("Я его ещё не запускал — скажи «запусти код», и проверю в деле.")
            elif files and any(f.endswith((".html", ".htm")) for f in files) and not opened["browser"]:
                facts.append("Чтобы посмотреть сайт, скажи «покажи сайт» — открою в браузере.")
            for pr in [pr for proj_ in sorted({t.split("/")[0] for t in files if "/" in t}) for pr in check_web(proj_)]:
                facts.append("⚠ " + pr)
            left = [t for t in dict.fromkeys(touched) if _has_stub(t)]
            if left:
                facts.append("⚠ В файлах " + ", ".join(left) + " остались недописанные места — скажи «доработай», допишу.")
            if creating and not files:
                facts.append("⚠ Файлы создать не получилось — попробуй сформулировать задачу иначе.")
            proj = (files[0].split("/")[0] if files and "/" in files[0] else ".") if files else None
            if not proj:    # «запусти / покажи сайт» без новых файлов — это последний проект
                try:
                    proj = LAST_FILE.read_text(encoding="utf-8").strip() or None
                except Exception:
                    proj = None
            if files and proj:
                try:
                    LAST_FILE.write_text(proj, encoding="utf-8")
                except Exception:
                    pass
            # гарантии без надежды на нейросеть: проект виден в VS Code, сайт — в браузере, если просили
            if files and proj and not opened["vscode"]:
                yield {"step": _step_line("open_in_vscode", {}, t_open_in_vscode(proj))}
            html = proj and next((_rel(h) for h in [_safe(proj) / "index.html"] if h.is_file()), None)
            if html and SHOW_RE.search(user_text) and not opened["browser"]:
                yield {"step": _step_line("open_in_browser", {}, t_open_in_browser(html))}
            yield "\n" + "\n".join(x for x in [final] + facts if x)
            return
        for call in calls:
            fn = call.get("function", {})
            name, args = fn.get("name", ""), fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            # продолжение работы («напиши CSS», «теперь JavaScript»): файл без папки — это файл последнего проекта
            if name in ("write_file", "read_file", "run_python") and last_proj and not new_project:
                pth = str(args.get("path", "")).replace("\\", "/").lstrip("/")
                if pth and "/" not in pth:
                    args = {**args, "path": f"{last_proj}/{pth}"}
            if name not in IMPL or (name == "run_python" and not allow_run):
                result = f"инструмент {name} недоступен"
            else:
                try:
                    result = IMPL[name](**{k: v for k, v in args.items() if isinstance(v, str)})
                except PermissionError as e:
                    result = f"запрещено: {e}"
                except TypeError as e:
                    result = f"неверные параметры: {e}"
                except Exception as e:
                    result = f"ошибка: {e}"
            log.info("agent %s(%s) -> %s", name, args.get("path", ""), result[:120].replace("\n", " "))
            if name == "write_file" and not result.startswith(("запрещено", "ошибка", "неверные")):
                touched.append(str(args.get("path", "")).replace("\\", "/").lstrip("/"))
                wrote_since_run = True
            if name == "run_python" and result != f"инструмент {name} недоступен":
                note_run(result)
            if name == "open_in_vscode" and result.startswith("открыто"):
                opened["vscode"] = True
            if name == "open_in_browser" and result.startswith("открыто"):
                opened["browser"] = True
            yield {"step": _step_line(name, args, result)}
            msgs.append({"role": "tool", "content": result, "tool_name": name})
    yield "\nОстановился: задача заняла слишком много шагов. Скажи, что доделать, — продолжу."
