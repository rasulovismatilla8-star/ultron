"""Agent Room — команда ИИ-агентов через OpenRouter (все модели работают в облаке, память ПК не тратится).

Роли (модель каждой выбирается в настройках, ROOM_<РОЛЬ>):
  креатор   — разбивает задачу на подзадачи, предлагает идеи и концепцию;
  ресерчер  — ищет в интернете нужные факты, API, документацию;
  кодер     — пишет код (новая папка «… by ultron» в папке пользователя, чужие файлы не трогает);
  тестер    — проверяет код, пишет тест; тест на Python запускается в папке задачи (до 60 с);
  аналитик  — финальный разбор: что получилось, риски, что улучшить — коротко для Ультрона.

Ход работы публикуется в state() — вкладка Agent Room рисует по нему персонажей и их реплики.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx

import config

log = logging.getLogger("altron.room")
API = "https://openrouter.ai/api/v1"
CREATE_NO_WINDOW = 0x08000000

ROLES = [
    {"key": "creator", "name": "Креатор", "setting": "ROOM_CREATOR", "color": "#ff9f43",
     "job": "идеи, подзадачи, концепции"},
    {"key": "researcher", "name": "Ресерчер", "setting": "ROOM_RESEARCHER", "color": "#4dabf7",
     "job": "поиск в интернете"},
    {"key": "coder", "name": "Кодер", "setting": "ROOM_CODER", "color": "#e8a87c",
     "job": "пишет код"},
    {"key": "tester", "name": "Тестер", "setting": "ROOM_TESTER", "color": "#76d275",
     "job": "проверяет и тестирует"},
    {"key": "analyst", "name": "Аналитик", "setting": "ROOM_ANALYST", "color": "#b197fc",
     "job": "разбор и выводы"},
]
ROLE = {r["key"]: r for r in ROLES}

WANT_RE = re.compile(r"agent\s*room|эйджент\s*рум|агент\w*\s+рум|(через|с помощью|позови|собери|подключи|используй)\s+"
                     r"(команд\w+\s+)?агент|команд\w+\s+агент|агентам\b", re.I)
IMPROVE_RE = re.compile(r"\b(доработ\w*|улучш\w*|прокачай|переделай|допиши|добав\w*\s+в\s+(проект|игр|сайт|змейк|прилож)\w*)", re.I)
HEAVY_RE = re.compile(r"(напиши|создай|сделай|разработай|запрограммируй)\b.{3,200}\b(и|потом|затем|а потом)\s+"
                      r"(проверь|протестируй|потестируй|оттестируй|прогони тест)", re.I)
RISKY_CODE = re.compile(r"rmtree|os\.remove|os\.unlink|\.unlink\(|os\.rmdir|subprocess|os\.system|os\.popen|"
                        r"winreg|ctypes|shutil\.move|format\s+c:|requests\.|urllib|socket|httpx|open\([^)]*['\"][a-zA-Z]:",
                        re.I)

_lock = threading.Lock()
_state: dict = {"job": None, "agents": {r["key"]: {"state": "idle", "bubble": ""} for r in ROLES},
                "events": [], "history": []}
_notify = None          # server ставит сюда функцию «сообщить пользователю»


# ---------------------------------------------------------------- настройки и модели

def key() -> str:
    return (config.get("OPENROUTER_API_KEY") or "").strip()


def ready() -> bool:
    return bool(key())


def model_for(role: str) -> str:
    return (config.get(ROLE[role]["setting"]) or "").strip()


def wants(text: str) -> bool:
    t = (text or "").strip()
    if WANT_RE.search(t):
        return True
    return config.get_bool("ROOM_AUTO") and bool(HEAVY_RE.search(t))


_models_cache = {"ts": 0.0, "items": []}


async def models() -> list:
    """Список моделей OpenRouter (публичный, без ключа), кеш на 6 часов."""
    if _models_cache["items"] and time.time() - _models_cache["ts"] < 6 * 3600:
        return _models_cache["items"]
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{API}/models")
        r.raise_for_status()
        items = []
        for m in r.json().get("data", []):
            p = m.get("pricing") or {}
            try:
                free = float(p.get("prompt") or 0) == 0 and float(p.get("completion") or 0) == 0
            except ValueError:
                free = False
            items.append({"id": m["id"], "name": m.get("name") or m["id"], "free": free,
                          "ctx": m.get("context_length") or 0})
    items.sort(key=lambda x: x["id"])
    _models_cache.update(ts=time.time(), items=items)
    return items


async def check() -> tuple[bool, str]:
    """Проверка ключа OpenRouter: лимит и остаток (запрос бесплатный)."""
    if not key():
        return False, "ключ OpenRouter не задан"
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{API}/key", headers={"Authorization": f"Bearer {key()}"})
        if r.status_code == 401:
            return False, "ключ неверный (OpenRouter не принял его)"
        r.raise_for_status()
        d = r.json().get("data") or {}
        left = d.get("limit_remaining")
        used = d.get("usage")
        tier = "бесплатный" if d.get("is_free_tier") else "платный"
        txt = f"ключ работает, тариф {tier}"
        if used is not None:
            txt += f", потрачено ${float(used):.2f}"
        if left is not None:
            txt += f", осталось ${float(left):.2f}"
        return True, txt
    except httpx.HTTPError as e:
        return False, f"нет связи с OpenRouter: {str(e)[:100]}"


# запасные бесплатные модели: если модель роли перегружена у провайдера, берём следующую
FREE_FALLBACKS = ["nvidia/nemotron-3.5-super-vl:free", "meta/muse-ember-1.1:free", "google/gemma-4-31b-it:free",
                  "nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter/free"]


async def ask(role: str, system: str, user: str, web: bool = False, max_tokens: int = 6000,
              images: list | None = None) -> str:
    """Ответ модели роли; если она перегружена — запасная бесплатная модель (роль та же)."""
    main = model_for(role)
    chain = [main] + ([m for m in FREE_FALLBACKS if m != main][:2] if main.endswith(":free") or main == "openrouter/free" else [])
    err = None
    for i, m in enumerate(chain):
        try:
            if i:
                log.info("room: %s busy, trying %s", main, m)
                _event(role, f"Модель занята — подменяю на {m.split('/')[-1].replace(':free', '')}", "work")
            return await _ask_model(m, role, system, user, web, max_tokens, images)
        except RuntimeError as e:
            err = e
            if "дневной лимит" in str(e) or not re.search(r"429|rate|не ответил|5\d\d", str(e)):
                raise
    raise err


async def _ask_model(model: str, role: str, system: str, user: str, web: bool, max_tokens: int,
                     images: list | None = None) -> str:
    """Один ответ модели через OpenRouter (OpenAI-совместимый API). images — PNG в base64 (снимок страницы)."""
    content = user
    if images:
        content = [{"type": "text", "text": user}] + [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b}} for b in images]
    body = {"model": model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
    if web:
        body["plugins"] = [{"id": "web", "max_results": 5}]
    headers = {"Authorization": f"Bearer {key()}", "X-Title": "ULTRON Agent Room"}
    last = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=20)) as c:
                r = await c.post(f"{API}/chat/completions", json=body, headers=headers)
            if r.status_code == 429 and "per-day" in r.text.lower():
                raise RuntimeError("закончился дневной лимит бесплатных запросов OpenRouter — продолжим завтра")
            if r.status_code == 429 or r.status_code >= 500:
                last = f"{r.status_code}: {r.text[:200]}"
                await asyncio.sleep(4 * (attempt + 1))        # бесплатные модели часто упираются в лимит
                continue
            if r.status_code >= 400:
                if (web or images) and attempt == 0:
                    body.pop("plugins", None)                # модель без поиска — отвечаем без него
                    if images:                               # модель не видит картинки — только текст
                        body["messages"][1]["content"] = user + "\n\n(Снимок страницы модель не принимает — оцени по коду.)"
                    continue
                raise RuntimeError(f"OpenRouter {r.status_code}: {r.text[:200]}")
            d = r.json()
            if d.get("error"):
                raise RuntimeError(str(d["error"])[:200])
            return (d["choices"][0]["message"].get("content") or "").strip()
        except httpx.HTTPError as e:
            last = str(e)
            await asyncio.sleep(3)
    raise RuntimeError(f"{ROLE[role]['name']} не ответил: {last}")


# ---------------------------------------------------------------- состояние для вкладки

def _event(role: str | None, text: str, kind: str = "say"):
    with _lock:
        _state["events"].append({"ts": time.time(), "role": role, "kind": kind, "text": text[:600]})
        _state["events"] = _state["events"][-80:]
        if role:
            a = _state["agents"][role]
            a["bubble"] = text[:140]
            a["state"] = {"work": "working", "say": "talking", "done": "done", "error": "error"}.get(kind, "talking")


def _agent(role: str, st: str, bubble: str | None = None):
    with _lock:
        _state["agents"][role]["state"] = st
        if bubble is not None:
            _state["agents"][role]["bubble"] = bubble[:140]


def state() -> dict:
    pend = pending()
    with _lock:
        return {"pending": pend, "ask": asks(),
                "job": dict(_state["job"]) if _state["job"] else None,
                "agents": {k: dict(v) for k, v in _state["agents"].items()},
                "events": list(_state["events"][-40:]),
                "history": list(_state["history"][-10:]),
                "roles": [{**r, "model": model_for(r["key"])} for r in ROLES],
                "ready": ready()}


def busy() -> bool:
    j = _state["job"]
    return bool(j and j.get("status") == "running")


# ---------------------------------------------------------------- разбор ответов

def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except Exception:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception:
            return {}


FILE_RE = re.compile(r"^=== FILE:\s*(.+?)\s*===\s*\n(.*?)^=== END ===", re.S | re.M)


def _files(text: str) -> list[tuple[str, str]]:
    out = []
    for name, body in FILE_RE.findall(text or ""):
        name = name.strip().strip("`'\"").replace("\\", "/").lstrip("/")
        if ".." in name.split("/") or re.match(r"^[a-zA-Z]:", name) or not name:
            continue
        body = re.sub(r"^```[\w+-]*\n|\n```\s*$", "", body.strip("\n")) + "\n"
        out.append((name, body))
    return out


def _ru2lat(w: str) -> str:
    import devflow
    return devflow._ru2lat(w)


def projects_dir() -> Path:
    """Куда класть созданные проекты: папка пользователя (его локальное портфолио) или PROJECTS_DIR."""
    return Path(config.get("PROJECTS_DIR") or Path.home())


def workspace(title: str, folder_name: str = "") -> Path:
    """Новая папка проекта рядом с остальными проектами пользователя: «snake-game-by-ultron».
    Без пробелов — чтобы `cd` в терминале и Live Server в VS Code работали без кавычек."""
    raw = (folder_name or "").strip().lower()
    if not re.search(r"[a-z]", raw):
        raw = " ".join(_ru2lat(w) for w in (title or "project").lower().split()[:3])
    name = re.sub(r"[\s\-_]+", "-", re.sub(r"[^a-z0-9 \-_]", " ", raw).strip()).strip("-")[:40] or "project"
    name = f"{name}-by-ultron"
    base = projects_dir()
    p, i = base / name, 2
    while p.exists():                       # всегда новая папка — чужие проекты не перезаписываем
        p, i = base / f"{name}-{i}", i + 1
    p.mkdir(parents=True)
    return p


def _write(ws: Path, files: list[tuple[str, str]]) -> list[str]:
    written = []
    for name, body in files[:30]:
        p = (ws / name).resolve()
        if not str(p).startswith(str(ws.resolve())):
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        written.append(name)
    return written


def _code_dump(ws: Path, limit: int = 60000) -> str:
    parts, total = [], 0
    for p in sorted(ws.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".md",
                                                ".txt", ".java", ".cpp", ".c", ".go", ".rs", ".cs"):
            t = p.read_text(encoding="utf-8", errors="replace")
            chunk = f"=== FILE: {p.relative_to(ws).as_posix()} ===\n{t}\n=== END ===\n"
            if total + len(chunk) > limit:
                break
            parts.append(chunk)
            total += len(chunk)
    return "".join(parts)


def _run_python_tests(ws: Path, test_name: str) -> tuple[bool | None, str]:
    """Запуск теста только в папке задачи, с таймаутом; опасный код не запускаем вовсе."""
    code = "".join(p.read_text(encoding="utf-8", errors="replace") for p in ws.rglob("*.py"))
    bad = RISKY_CODE.search(code)
    if bad:
        return None, f"не запускал: в коде есть «{bad.group(0)}» — проверил только чтением"
    exe = sys.executable.replace("pythonw.exe", "python.exe")
    try:
        r = subprocess.run([exe, "-E", "-s", test_name], cwd=str(ws), capture_output=True, text=True, timeout=60,
                           creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        out = (r.stdout + "\n" + r.stderr).strip()
        return r.returncode == 0, out[-3000:]
    except subprocess.TimeoutExpired:
        return False, "тест не завершился за 60 секунд"


EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
PROBE = ("<script>window.__ue=[];addEventListener('error',function(e){var t=e.target;"
         "__ue.push(t&&t!==window&&(t.src||t.href)?'не загрузился файл: '+(t.src||t.href):"
         "(e.message||'ошибка')+(e.lineno?' (строка '+e.lineno+')':''))},true);"
         "addEventListener('unhandledrejection',function(e){__ue.push('promise: '+e.reason)});"
         # «играем»: жмём кнопку старта и клавиши — ошибки, которые видны только в игре, тоже ловим
         "setTimeout(function(){try{var bs=[].slice.call(document.querySelectorAll('button,[role=button],a,.btn'));"
         "var s=bs.filter(function(x){return /начать|старт|играть|start|play|go\\b/i.test(x.textContent||'')})[0];"
         "if(s)s.click();}catch(e){__ue.push('клик по кнопке старта: '+e.message)}},700);"
         "function __k(k,c){['keydown','keyup'].forEach(function(t){var ev=new KeyboardEvent(t,{key:k,code:c,bubbles:true});"
         "document.dispatchEvent(ev);window.dispatchEvent(ev)})}"
         "setTimeout(function(){__k('Enter','Enter');__k(' ','Space')},900);"
         "setTimeout(function(){__k('ArrowUp','ArrowUp')},1400);setTimeout(function(){__k('ArrowLeft','ArrowLeft')},2000);"
         "setTimeout(function(){__k('ArrowDown','ArrowDown')},2600);"
         "setTimeout(function(){var b=document.body;document.title='__UC__'+JSON.stringify({e:__ue,"
         "t:(b?b.innerText:'').trim().length,n:document.querySelectorAll('body *').length})},3800)</script>")


def _edge() -> str | None:
    import os
    return next((p for p in EDGE_PATHS if os.path.exists(p)), None)


def _web_check(ws: Path) -> dict:
    """Открывает index.html проекта в невидимом браузере: ошибки JavaScript, битые ссылки на файлы,
    пустая страница, плюс снимок экрана (PNG base64) — для тестера-дизайнера."""
    import base64
    import tempfile
    res = {"errors": [], "static": [], "shot": "", "ran": False}
    idx = ws / "index.html"
    if not idx.exists():
        htmls = sorted(ws.rglob("*.html"))
        if not htmls:
            return res
        res["static"].append("нет index.html в корне проекта (Live Server откроет пустой список файлов)")
        idx = htmls[0]
    html = idx.read_text(encoding="utf-8", errors="replace")
    # ссылки на локальные файлы должны существовать
    for ref in re.findall(r"""(?:src|href)\s*=\s*["']([^"'#?]+)""", html, re.I):
        if re.match(r"^(https?:|data:|mailto:|tel:|//|javascript:)", ref) or not ref.strip():
            continue
        if not (idx.parent / ref).resolve().exists():
            res["static"].append(f"index.html ссылается на несуществующий файл {ref}")
    if re.search(r"""type\s*=\s*["']module["']""", html, re.I):
        res["static"].append("type=\"module\" не работает при открытии файла двойным щелчком — убрать модули")
    edge = _edge()
    if not edge:
        return res
    probe = idx.parent / "__ultron_check.html"
    try:
        m = re.search(r"<head[^>]*>", html, re.I)
        probe.write_text(html[:m.end()] + PROBE + html[m.end():] if m else PROBE + html, encoding="utf-8")
        prof = tempfile.mkdtemp(prefix="ultron-edge-")
        base = [edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--mute-audio", "--no-first-run", "--allow-file-access-from-files",
                f"--user-data-dir={prof}", "--window-size=1280,800"]
        r = subprocess.run(base + ["--virtual-time-budget=5500", "--dump-dom", probe.as_uri()], capture_output=True,
                           text=True, timeout=45, creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        t = re.search(r"<title>__UC__(.*?)</title>", r.stdout or "", re.S)
        if t:
            import html as _h
            d = json.loads(_h.unescape(t.group(1)))
            res["ran"] = True
            root = idx.parent.as_uri() + "/"
            res["errors"] = [str(x).replace(root, "")[:200] for x in d.get("e") or []][:8]
            if d.get("n", 0) < 3:
                res["errors"].append("страница пустая — на экране ничего нет")
        else:
            res["errors"].append("страница не успела загрузиться или зависла (бесконечный цикл?)")
        shot = Path(prof) / "shot.png"
        subprocess.run(base + ["--virtual-time-budget=2500", f"--screenshot={shot}", idx.as_uri()],
                       capture_output=True, timeout=45, creationflags=CREATE_NO_WINDOW)
        if shot.exists():
            res["shot"] = base64.b64encode(shot.read_bytes()).decode()
    except Exception as e:
        log.warning("web check failed: %s", e)
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
        if "prof" in locals():
            import shutil
            shutil.rmtree(prof, ignore_errors=True)       # временный профиль браузера
    return res


def _missing_refs(ws: Path) -> list[str]:
    """Локальные файлы, на которые ссылаются HTML-страницы проекта, но которых нет."""
    lost = []
    for page in ws.rglob("*.html"):
        if page.name.startswith("__ultron"):
            continue
        html = page.read_text(encoding="utf-8", errors="replace")
        for ref in re.findall(r"""(?:src|href)\s*=\s*["']([^"'#?]+)""", html, re.I):
            if re.match(r"^(https?:|data:|mailto:|tel:|//|javascript:)", ref) or not ref.strip():
                continue
            if not (page.parent / ref).resolve().exists():
                rel = (page.parent / ref).resolve()
                try:
                    rel = rel.relative_to(ws.resolve()).as_posix()
                except ValueError:
                    continue
                if rel not in lost and re.search(r"\.(js|css|html|json)$", rel, re.I):
                    lost.append(rel)
    return lost[:6]


def _web_report(chk: dict) -> str:
    lines = []
    if chk["static"]:
        lines.append("Проблемы со структурой: " + "; ".join(chk["static"]))
    if chk["errors"]:
        lines.append("Ошибки в браузере: " + "; ".join(chk["errors"]))
    elif chk["ran"]:
        lines.append("В браузере страница открылась без ошибок JavaScript.")
    return "\n".join(lines)


# ---------------------------------------------------------------- сценарий

QUESTIONS_SYS = ("Ты — Креатор в команде ИИ-агентов. Прежде чем команда начнёт, задай руководителю 2-4 коротких "
                 "уточняющих вопроса, от которых сильнее всего зависит результат: стиль и настроение, главные фишки, "
                 "для кого и на каком устройстве, тематика/сеттинг. В каждом вопросе — 2-3 варианта ответа в скобках, "
                 "чтобы ответить можно было одним словом. Вопросы по-русски, разговорные, до 15 слов (их зачитают "
                 "голосом). Если задача уже описана подробно — меньше вопросов. Верни ТОЛЬКО JSON: "
                 "{\"questions\": [\"…\"]}.")
DEFAULT_QUESTIONS = [
    "Какой стиль: неон и киберпанк, минимализм или яркий мультяшный?",
    "Какие фишки обязательно нужны: звуки, рекорды, уровни, анимации?",
    "Где будете пользоваться: на компьютере, на телефоне или везде?",
]
SKIP_RE = re.compile(r"сам\w*\s+(реши|выбер|придума)|на (твой|ваш|своё|свой) (вкус|усмотрение)|без вопрос|"
                     r"как хочешь|не важно|неважно|любой|удиви|делай как|на твоё", re.I)
CANCEL_RE = re.compile(r"^\W*(отмена|отмени\w*|не надо|отбой|стоп|забудь|передумал)\b", re.I)

CREATOR_SYS = ("Ты — Креатор и арт-директор в команде ИИ-агентов, уровень топовой дизайн-студии (Awwwards, "
               "лучшие инди-игры). Твоё дело — сильная идея, концепция, дизайн и разбиение на подзадачи. Не делай "
               "«учебный пример»: придумай продукт, который хочется показать друзьям — с характером, вау-моментами, "
               "живой анимацией и продуманными мелочами. Учитывай ответы руководителя на уточняющие вопросы. "
               "Отвечай по-русски. Верни ТОЛЬКО JSON: {\"title\": \"короткое название\", \"folder_name\": \"имя "
               "папки проекта по-английски, 1-3 слова строчными через дефис, например neon-snake\", \"summary\": "
               "\"одна фраза, что делаем\", \"concept\": \"2-3 предложения: идея, настроение, чем запомнится\", "
               "\"design\": {\"style\": \"визуальный стиль\", \"palette\": [\"5-6 цветов HEX: фон, поверхность, "
               "акцент, второй акцент, текст\"], \"fonts\": \"шрифты Google Fonts: заголовки + текст\", "
               "\"motion\": [\"3-5 анимаций и переходов: появление, hover, частицы, параллакс, тряска экрана…\"], "
               "\"wow\": [\"2-3 вау-детали, ради которых это запомнят\"], \"layout\": \"экраны/секции и их порядок\"}, "
               "\"features\": [\"4-8 конкретных функций\"], \"ideas\": [\"2-4 идеи на будущее\"], "
               "\"subtasks\": [\"3-6 конкретных шагов\"], "
               "\"needs_research\": true/false (нужны свежие факты из интернета, API, документация), "
               "\"needs_code\": true/false (нужно написать программу/сайт/игру/скрипт), "
               "\"language\": \"python|javascript|html|другое\", "
               "\"search_queries\": [\"1-3 коротких поисковых запроса для интернета, если needs_research\"]}.")
RESEARCH_SYS = ("Ты — Ресерчер в команде ИИ-агентов. Найди в интернете то, что нужно команде: актуальные факты, "
                "библиотеки, API, примеры, подводные камни. Пиши по-русски, сжато, пунктами, только полезное "
                "для задачи (до 250 слов). Ссылки — в конце, если важны.")
CODER_SYS = ("Ты — Кодер в команде ИИ-агентов. Пиши рабочий, законченный код без заглушек. Каждый файл выводи "
             "строго так:\n=== FILE: относительный/путь.ext ===\n<содержимое>\n=== END ===\n"
             "Без markdown-обёрток ```. Код не должен удалять файлы, ходить в сеть или запускать команды, если "
             "задача прямо этого не требует. Для Python — только стандартная библиотека, если не сказано иное. "
             "Проект открывают в VS Code, поэтому структура строго такая:\n"
             "- САЙТ / БРАУЗЕРНАЯ ИГРА: index.html в корне (точка входа, именно это имя), отдельные style.css и "
             "script.js рядом, подключённые из index.html относительными путями (<link href=\"style.css\">, "
             "<script src=\"script.js\" defer>). Никаких ES-модулей (type=module), fetch локальных файлов и сборщиков "
             "— страница должна работать и через Live Server, и двойным щелчком по index.html. Игра сразу рисует "
             "стартовый экран (не пустой canvas), управление и кнопка «Начать» видны.\n"
             "- PYTHON: точка входа main.py в корне (запуск: python main.py), модули рядом, без относительных "
             "импортов через точку; сторонние пакеты — только если нужны, тогда requirements.txt.\n"
             "- Всегда README.md по-русски: что это и как запустить в VS Code (Live Server: правый клик по index.html → "
             "Open with Live Server; или в терминале VS Code: start index.html / python main.py).\n"
             "Пути в файлах — только относительные, без пробелов.\n"
             "ПЛАНКА КАЧЕСТВА — как у профессиональной студии, а не учебный пример:\n"
             "- Строго следуй дизайну креатора: палитра через CSS-переменные (:root), шрифты Google Fonts через "
             "<link> (с запасным системным шрифтом), стиль, анимации и вау-детали — все реализованы.\n"
             "- Живость: плавные переходы (transition, @keyframes, cubic-bezier), hover/active у всего кликабельного, "
             "появление элементов, мягкие тени и свечение, адаптивность под телефон (media queries), без «голого» "
             "HTML и стандартных серых кнопок.\n"
             "- ИГРА: красивый стартовый экран с названием и анимированным фоном, плавный игровой цикл на "
             "requestAnimationFrame (с учётом времени кадра), частицы и эффекты при событиях (съел/попал/проиграл), "
             "лёгкая тряска экрана, звуки через Web Audio API (сгенерированные осциллятором, с кнопкой «звук вкл/выкл»), "
             "счёт и рекорд в localStorage, пауза (P/Esc), экран проигрыша с рестартом, рост сложности, управление "
             "клавиатурой И касаниями/свайпами на телефоне, подсказка управления на экране.\n"
             "- САЙТ: эффектный первый экран (hero) с анимированным фоном или градиентом, появление секций при "
             "прокрутке (IntersectionObserver), продуманная типографика и отступы, карточки с hover-эффектами, "
             "мобильное меню, настоящий текст по теме (не lorem ipsum).\n"
             "- PYTHON-приложение с окном — tkinter с собственной цветовой темой, а не серыми виджетами по умолчанию.\n"
             "После файлов — 2-3 строки по-русски: как запустить.")
DESIGN_REVIEW = ("Для сайта/игры к сообщению приложен снимок страницы сразу после открытия и список ошибок "
                 "JavaScript из браузера. Оцени и как дизайнер: выглядит ли это профессионально, красиво и "
                 "живо, соответствует ли дизайну креатора, нет ли пустого экрана, налезающих элементов, "
                 "нечитаемого текста. Ошибки JavaScript, пустой экран и битые ссылки на файлы — всегда ok=false. "
                 "Серьёзные проблемы дизайна (выглядит как черновик) — тоже ok=false, с конкретными правками.")
TESTER_SYS = ("Ты — Тестер в команде ИИ-агентов. Проверь код: логика, крайние случаи, ошибки. Отвечай ТОЛЬКО JSON: "
              "{\"ok\": true/false, \"issues\": [\"конкретные проблемы по-русски\"], \"test\": {\"path\": "
              "\"test_room.py\", \"content\": \"код теста\"} или null}. Тест — только для Python: самодостаточный "
              "скрипт на unittest или assert, импортирует модули проекта, без сети и без удаления файлов, "
              "завершается кодом 0 при успехе. Для не-Python проектов test = null. " + DESIGN_REVIEW)
ANALYST_SYS = ("Ты — Аналитик в команде ИИ-агентов. Сделай финальный разбор работы команды для руководителя: "
               "что получилось, насколько надёжно, главные риски, что улучшить. По-русски, 3-5 коротких "
               "предложений, без markdown, без списков — это будет зачитано голосом.")


async def run(task: str, answers: str = "", folder: str = "") -> dict:
    """Полный цикл команды. answers — ответы руководителя на вопросы креатора.
    Возвращает {"ok", "summary", "folder", "files"}."""
    if not ready():
        return {"ok": False, "summary": "Ключ OpenRouter не задан — добавьте его в настройках."}
    if busy():
        return {"ok": False, "summary": "Команда уже занята другой задачей."}
    jid = uuid.uuid4().hex[:8]
    with _lock:
        _state["job"] = {"id": jid, "task": task, "status": "running", "stage": "creator", "started": time.time(),
                         "folder": "", "files": [], "summary": ""}
        _state["events"] = []
        for a in _state["agents"].values():
            a.update(state="idle", bubble="")
    _event(None, f"Новая задача: {task}", "task")
    result = {"ok": False, "summary": "", "folder": "", "files": []}
    try:
        # 1. Креатор
        _stage("creator")
        _event("creator", "Придумываю концепцию и дизайн…", "work")
        wish = f"Задача: {task}" + (f"\n\nОтветы руководителя на уточняющие вопросы:\n{answers}" if answers else "")
        base = Path(folder) if folder else None
        if base:
            # доработка существующего проекта: резервная копия, потом команда видит текущий код
            bak = _backup(base)
            _event(None, f"Дорабатываю проект {base.name} (резервная копия: {bak.name})", "task")
            wish += ("\n\nЭТО ДОРАБОТКА СУЩЕСТВУЮЩЕГО ПРОЕКТА — не переписывай с нуля, сохрани то, что работает, "
                     "и улучши по задаче. folder_name не важен.\nТекущий код проекта:\n" + _code_dump(base, 30000))
        plan = _json(await ask("creator", CREATOR_SYS, wish, max_tokens=8000)) or {}
        title = plan.get("title") or task[:40]
        subtasks = plan.get("subtasks") or []
        ideas = plan.get("ideas") or []
        needs_code = bool(plan.get("needs_code", True))
        design = plan.get("design") if isinstance(plan.get("design"), dict) else {}
        _event("creator", (plan.get("concept") or plan.get("summary") or title) +
               (f" Стиль: {design.get('style')}." if design.get("style") else "") +
               (" Фишки: " + "; ".join(map(str, (design.get("wow") or [])[:3])) if design.get("wow") else ""), "done")
        with _lock:
            _state["job"].update(title=title, palette=[str(c) for c in (design.get("palette") or [])][:6])
        brief = f"{wish}\nПлан и дизайн креатора: {json.dumps(plan, ensure_ascii=False)}"

        # 2. Ресерчер
        research = ""
        if plan.get("needs_research", not needs_code):
            _stage("researcher")
            _event("researcher", "Ищу в интернете…", "work")
            research = await ask("researcher", RESEARCH_SYS, brief + await _web_material(plan, task),
                                 web=(config.get("ROOM_WEB") or "free") == "openrouter", max_tokens=8000)
            _event("researcher", research[:400], "done")
            brief += f"\n\nНаходки ресерчера:\n{research}"

        files: list[str] = []
        ws = None
        test_report = ""
        unresolved = ""
        if needs_code:
            # 3. Кодер
            ws = base or workspace(title, str(plan.get("folder_name") or ""))
            with _lock:
                _state["job"]["folder"] = str(ws)
            _stage("coder")
            _event("coder", "Пишу код…", "work")
            code = await ask("coder", CODER_SYS + (" Это доработка: выводи только изменённые и новые файлы, "
                                                   "каждый целиком." if base else ""), brief, max_tokens=32000)
            files = _write(ws, _files(code))
            if not files:                                   # не по формату — сохраняем как есть, чтобы не пропало
                (ws / "ответ_кодера.md").write_text(code, encoding="utf-8")
                files = ["ответ_кодера.md"]
            # ответ модели оборвался и каких-то файлов нет (index.html ссылается на script.js, а его нет) — дописать
            for _ in range(2):
                lost = _missing_refs(ws)
                if not lost:
                    break
                _event("coder", "Дописываю недостающие файлы: " + ", ".join(lost), "work")
                more = await ask("coder", CODER_SYS + " Выведи ТОЛЬКО недостающие файлы, целиком.",
                                 f"{brief}\n\nУже написано:\n{_code_dump(ws)}\n\nНе хватает файлов: {', '.join(lost)}. "
                                 "Напиши их полностью, согласованно с уже написанным кодом (те же id, классы, функции).",
                                 max_tokens=32000)
                files += [f for f in _write(ws, _files(more)) if f not in files]
            _event("coder", f"Готово: {', '.join(files[:6])}", "done")

            # 4. Тестер (+ до 2 исправлений кодером)
            for round_ in range(3):
                _stage("tester")
                _event("tester", "Проверяю код…" if round_ == 0 else "Перепроверяю исправления…", "work")
                web = {"errors": [], "static": [], "shot": "", "ran": False}
                if any(ws.rglob("*.html")):
                    _event("tester", "Открываю в браузере, смотрю ошибки и дизайн…", "work")
                    web = await asyncio.to_thread(_web_check, ws)
                web_txt = _web_report(web)
                verdict = _json(await ask("tester", TESTER_SYS, f"{brief}\n\nКод проекта:\n{_code_dump(ws)}" +
                                          (f"\n\nПроверка в браузере:\n{web_txt}" if web_txt else ""),
                                          max_tokens=12000, images=[web["shot"]] if web["shot"] else None)) or {}
                issues = [str(i) for i in (verdict.get("issues") or [])][:8]
                # ошибки браузера — факт, а не мнение модели: их исправляют всегда
                issues = web["static"] + web["errors"] + [i for i in issues if i not in web["errors"]]
                if web["static"] or web["errors"]:
                    verdict["ok"] = False
                ran, out = None, ""
                t = verdict.get("test") or None
                if isinstance(t, dict) and t.get("content") and str(t.get("path", "")).endswith(".py"):
                    tp = re.sub(r"[^\w.\-/]", "", str(t["path"])).lstrip("/") or "test_room.py"
                    _write(ws, [(tp, t["content"])])
                    if tp not in files:
                        files.append(tp)
                    ran, out = await asyncio.to_thread(_run_python_tests, ws, tp)
                ok = bool(verdict.get("ok", True)) and ran is not False
                last = next((ln for ln in reversed(out.splitlines()) if ln.strip()), "") if out else ""
                if ran is True:
                    test_report = "Тесты пройдены."
                elif ran is False:
                    test_report = "Тест упал: " + last[:200] + "\n" + out[-1200:]
                elif out:
                    test_report = out
                elif web["ran"]:
                    test_report = ("В браузере открылось без ошибок." if not web["errors"] else
                                   "В браузере ошибки: " + "; ".join(web["errors"][:3]))
                parts = []
                if issues:
                    parts.append("Замечания: " + "; ".join(issues[:4]) + ".")
                if test_report:
                    parts.append(test_report.splitlines()[0])
                msg = (("Всё в порядке. " if ok else "") + " ".join(parts)).strip() or "Есть проблемы."
                _event("tester", msg, "done" if ok else "say")
                if ok or round_ == 2:
                    break
                _stage("coder")
                _event("coder", "Исправляю: " + "; ".join(issues[:3]), "work")
                fix = await ask("coder", CODER_SYS + " Выводи только изменённые файлы целиком.",
                                f"{brief}\n\nТекущий код:\n{_code_dump(ws)}\n\nЗамечания тестера:\n" +
                                "\n".join(issues) + (f"\n\nВывод теста:\n{out[-2000:]}" if out else ""),
                                max_tokens=32000)
                changed = _write(ws, _files(fix))
                files += [f for f in changed if f not in files]
                _event("coder", f"Исправил: {', '.join(changed[:6]) or 'ничего не изменилось'}", "done")
            if not ok:
                # последний раунд тестера нашёл проблемы — кодер исправляет ещё раз, а браузер перепроверяет
                # (без модели: факт «есть ошибки / нет ошибок» не зависит от её мнения)
                _stage("coder")
                _event("coder", "Последняя правка: " + "; ".join(issues[:3]), "work")
                fix = await ask("coder", CODER_SYS + " Выводи только изменённые файлы целиком.",
                                f"{brief}\n\nТекущий код:\n{_code_dump(ws)}\n\nЗамечания тестера:\n" + "\n".join(issues),
                                max_tokens=32000)
                changed = _write(ws, _files(fix))
                files += [f for f in changed if f not in files]
                remaining = issues
                if any(ws.rglob("*.html")):
                    _stage("tester")
                    _event("tester", "Финальная проверка в браузере…", "work")
                    web = await asyncio.to_thread(_web_check, ws)
                    remaining = web["static"] + web["errors"]
                    ok = not remaining
                    test_report = ("Финальная проверка в браузере (с нажатием «Старт» и клавиш): ошибок нет."
                                   if ok else "После всех правок в браузере остались ошибки: " + "; ".join(remaining[:3]))
                    _event("tester", test_report, "done" if ok else "error")
                else:
                    test_report = "Не всё исправлено. Последние замечания тестера: " + "; ".join(issues[:4])
            if not ok:
                unresolved = test_report

        # 5. Аналитик
        _stage("analyst")
        _event("analyst", "Подвожу итоги…", "work")
        material = brief + (f"\n\nФайлы: {', '.join(files)}\nПапка: {ws}\nПроверка: {test_report or 'без запуска'}"
                            f"\n\nКод:\n{_code_dump(ws, 20000)}" if ws else "")
        if not needs_code:
            material += f"\n\nИдеи креатора: {'; '.join(ideas)}"
        if unresolved:
            material += (f"\n\nВНИМАНИЕ, НЕ ИСПРАВЛЕНО: {unresolved}\nНе называй проект полностью рабочим — честно "
                         "скажи, что осталось починить.")
        try:
            summary = await ask("analyst", ANALYST_SYS + ("" if needs_code else
                                " Если кода нет — дай сам ответ на задачу: выводы и рекомендацию."), material,
                                max_tokens=6000)
            _event("analyst", summary, "done")
        except Exception as e:
            if not needs_code:
                raise
            # код уже готов и проверен — без разбора аналитика задача всё равно выполнена
            log.warning("analyst failed: %s", e)
            _event("analyst", "Не смог подвести итог (модель перегружена), но код готов.", "error")
            summary = (f"Готово: {', '.join(files[:4])}. " +
                       (test_report.splitlines()[0] if test_report else "Тестер проверил код.")).strip()
        entry = ws / "index.html" if ws and (ws / "index.html").exists() else (ws / "main.py" if ws and (ws / "main.py").exists() else None)
        result = {"ok": True, "summary": summary, "folder": str(ws or ""), "files": files, "title": title,
                  "entry": str(entry or "")}
    except Exception as e:
        log.exception("room job failed")
        _event(None, f"Сбой: {e}", "error")
        result = {"ok": False, "summary": f"Команда споткнулась: {str(e)[:160]}", "folder": "", "files": []}
    with _lock:
        _state["job"].update(status="done" if result["ok"] else "error", stage="", summary=result["summary"],
                             files=result.get("files", []), finished=time.time(), entry=result.get("entry", ""))
        _state["history"].append({"task": task, "ok": result["ok"], "ts": time.time(), "folder": result["folder"]})
        for a in _state["agents"].values():
            a["state"] = "idle"
    if _notify:
        try:
            _notify(result)
        except Exception:
            log.exception("room notify failed")
    return result


async def _web_material(plan: dict, task: str) -> str:
    """Бесплатный интернет для ресерчера: поиск самого Ультрона (Bing/DuckDuckGo/новости), страницы — текстом.
    Поиск OpenRouter платный, поэтому по умолчанию (ROOM_WEB=free) используем свой."""
    if (config.get("ROOM_WEB") or "free") != "free":
        return ""
    import websearch
    qs = [str(q).strip() for q in (plan.get("search_queries") or []) if str(q).strip()][:3] or [task[:120]]
    _event("researcher", "Ищу: " + "; ".join(qs), "work")
    found = await asyncio.gather(*[websearch.search(q, pages=2) for q in qs], return_exceptions=True)
    parts = []
    for q, res in zip(qs, found):
        if isinstance(res, Exception) or not res:
            continue
        parts.append(f"--- Поиск «{q}» ---\n" + websearch.build_context(res)[:5000])
    if not parts:
        return "\n\n(Поиск в интернете ничего не дал — опирайся на свои знания и предупреди об этом.)"
    return "\n\nМатериалы из интернета (свежие, используй их):\n" + "\n\n".join(parts)


def _stage(role: str):
    with _lock:
        if _state["job"]:
            _state["job"]["stage"] = role
        for k, a in _state["agents"].items():
            if k != role and a["state"] == "working":
                a["state"] = "idle"
    _agent(role, "working")


def start(task: str, answers: str = "", folder: str = "") -> bool:
    """Запустить команду в фоне (из голосового разговора — ответ приходит позже уведомлением)."""
    if busy() or not ready():
        return False
    with _lock:
        _state["pending"] = None
    threading.Thread(target=lambda: asyncio.run(run(task, answers, folder)), name="agent-room", daemon=True).start()
    return True


def _backup(folder: Path) -> Path:
    """Копия проекта перед доработкой — в данных Ультрона (не в папке пользователя)."""
    import shutil
    dst = config.DATA / "backups" / f"{folder.name}-{dt.datetime.now():%Y%m%d-%H%M%S}"
    shutil.copytree(folder, dst, ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__", ".venv", "venv"))
    return dst


def wants_improve(text: str):
    """«Доработай змейку: добавь уровни» → папка проекта (или None)."""
    if not IMPROVE_RE.search(text or ""):
        return None
    import portfolio
    p = portfolio.find(text)
    if p is None and re.search(r"(последн|прошл|этот|эту|его|её)\w*\s+(проект|игр|сайт)", text or "", re.I):
        j = _state.get("job") or {}
        p = Path(j["folder"]) if j.get("folder") and Path(j["folder"]).is_dir() else None
    return p


_quota = {"ts": 0.0, "data": None}


async def quota() -> dict | None:
    """Сколько бесплатных запросов OpenRouter осталось сегодня (сам запрос бесплатный, кеш 60 с)."""
    if not key():
        return None
    if _quota["data"] and time.time() - _quota["ts"] < 60:
        return _quota["data"]
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"{API}/key", headers={"Authorization": f"Bearer {key()}"})
        d = (r.json().get("data") or {}).get("free_model_daily_requests") or {}
        if d:
            _quota.update(ts=time.time(), data={"used": d.get("used", 0), "limit": d.get("limit", 50),
                                                "remaining": d.get("remaining", 0)})
    except Exception as e:
        log.info("quota failed: %s", e)
    return _quota["data"]


# ---------------------------------------------------------------- уточняющие вопросы перед работой

def asks() -> bool:
    return config.get_bool("ROOM_ASK")


def pending() -> dict | None:
    """Задача, по которой креатор задал вопросы и ждёт ответа (живёт 20 минут)."""
    with _lock:
        p = _state.get("pending")
        if p and time.time() - p["ts"] > 20 * 60:
            _state["pending"] = p = None
        return dict(p) if p else None


def cancel():
    with _lock:
        _state["pending"] = None
        _state["agents"]["creator"].update(state="idle", bubble="")


async def interview(task: str) -> list[str]:
    """Креатор задаёт 2-4 вопроса по задаче (если модель занята — общие вопросы о стиле и фишках)."""
    _agent("creator", "working", "Читаю задачу, готовлю вопросы…")
    try:
        qs = _json(await ask("creator", QUESTIONS_SYS, f"Задача: {task}", max_tokens=3000)).get("questions") or []
        qs = [re.sub(r"\s+", " ", str(q)).strip() for q in qs if str(q).strip()][:4]
    except Exception as e:
        log.warning("room interview failed: %s", e)
        qs = []
    qs = qs or list(DEFAULT_QUESTIONS)
    with _lock:
        _state["pending"] = {"task": task, "questions": qs, "ts": time.time()}
    _event("creator", "Пока не начали — пара вопросов: " + " ".join(qs), "say")
    return qs


def answer(text: str) -> tuple[str, bool]:
    """Ответ руководителя на вопросы креатора → запуск команды. (реплика Ультрона, запущено ли)."""
    p = pending()
    if not p:
        return "", False
    if CANCEL_RE.search(text or ""):
        cancel()
        return "[calm] Хорошо, отменил задачу для команды.", False
    ans = (text or "").strip()
    if SKIP_RE.search(ans):
        ans += "\n(Руководитель доверил решения креатору — выбери самые эффектные и современные варианты.)"
    qa = "\n".join(f"- {q}" for q in p["questions"]) + f"\nОтвет: {ans}"
    if not start(p["task"], qa):
        return "[calm] Команда ещё занята прошлой задачей. Как закончат — сообщу.", False
    return ("[proud] Принято. Креатор придумывает концепцию и дизайн, кодер напишет, тестер откроет в "
            "браузере и проверит. Ход работы — во вкладке Agent Room, итог скажу сам."), True
