"""Многошаговые задачи: OBSERVE → UNDERSTAND → PLAN → EXECUTE → VERIFY → REPORT.

Пример: «подготовь всё для работы над пиццерией: открой проект в VS Code, сделай громкость 20 и включи музыку».
- OBSERVE: перед началом Альтрон смотрит на рабочее пространство (context.py) — что открыто, какой проект;
- UNDERSTAND/PLAN: нейросеть понимает цель и первым делом составляет план (инструмент plan) — он виден в чате;
- EXECUTE: выполняет шаги инструментами из tools.py (только разрешёнными в настройках);
- VERIFY: каждый инструмент сам проверяет результат на ПК (окно появилось, громкость изменилась);
- REPORT: короткий итог 1–2 предложениями — его Альтрон говорит голосом; подробности остаются на экране.

Опасные шаги (закрыть программу, отправить сообщение, выключить ПК, всё из модулей с разрешением «спрашивать»)
задача НЕ выполняет сама: ставит себя на паузу и спрашивает «да/нет». После «да» продолжает с того же места.
"""
import asyncio
import json
import logging
import re
import secrets
import time

import httpx

import config
import context
import emotion
import llm
import memory
import persona
import tools

log = logging.getLogger("altron.tasks")

MAX_STEPS = 30          # «сделай за меня» по экрану — много мелких шагов (посмотрел → кликнул → проверил)

TASK_RULES = """РЕЖИМ ЗАДАЧИ. Ты сам выполняешь цель собеседника на его компьютере с помощью инструментов.
Работай по циклу:
1. OBSERVE — сводка рабочего пространства уже ниже. observe вызывай, только если надо проверить, что изменилось.
2. UNDERSTAND — пойми ЦЕЛЬ, а не только слова («подготовь всё для работы» = нужный проект, нужные программы).
3. PLAN — ПЕРВЫМ вызови plan: 1–6 коротких шагов. Не добавляй шагов, о которых не просили и которые не нужны для цели;
   то, что уже открыто (см. сводку), второй раз не открывай.
4. EXECUTE — выполняй шаги инструментами (можно несколько вызовов за раз).
5. VERIFY — смотри на ответ каждого инструмента: «✔» — получилось; «не получилось» / «не видно» — попробуй один раз
   иначе или честно сообщи. Никогда не утверждай то, чего не подтвердил инструмент.
6. REPORT — когда всё сделано, ответь БЕЗ вызова инструментов: 1–2 коротких предложения обычным текстом (без списков,
   без путей к файлам) — что сделано и что не вышло. Это прозвучит голосом.
Если для шага нет инструмента — не выдумывай, скажи об этом в итоге. Подтверждение опасных шагов система
запросит у собеседника сама — просто вызывай нужный инструмент. Начни ответ-итог с тега эмоции, например [calm].

У тебя ПОЛНЫЙ доступ к компьютеру собеседника — он сам так решил. Действуй уверенно, не переспрашивай по мелочам:
- Файлы и код: write_file пишет ЛЮБОЙ файл (полный рабочий код, не заглушки) и сразу открывает его в VS Code;
  относительный путь — от проекта, открытого в VS Code (узнать — vscode_state). Новый React/Vue/Next/Python/HTML-проект —
  new_project. Команды (npm, git, pip, python) — run_command; серверы и «npm run dev» — с new_window=true.
- VS Code: vscode_state — что открыто и код активного файла; vscode_open — открыть файл на строке;
  vscode_command — любая команда палитры (форматирование, git, терминал, расширения).
- Сообщения (send_message) отправляй сразу, когда просят. Zoom — инструмент zoom.
- Экран: look_screen → click / type_text / press_keys → снова look_screen, чтобы убедиться. Координаты click — в
  пикселях последнего снимка. Так ты можешь сделать в любой программе то же, что сделал бы человек мышью.
- «Сделай за меня»: собеседник не понимает инструкцию — разберись по снимку экрана, что нужно сделать, и сделай
  это сам до конца; в итоге коротко объясни, что сделал.
НИКОГДА сам не вводи пароли, коды из СМС, данные карт и не подтверждай оплату, покупки, переводы денег и удаление
аккаунтов — остановись и попроси собеседника сделать этот шаг самому."""

AUTOPILOT_RULES = """
РЕЖИМ АВТОПИЛОТА. Собеседник дал задание и смотрит, как ты сам работаешь на его компьютере — мышью и клавиатурой,
как человек: браузер (GitHub, сайты), любые программы. Он видит робота в углу экрана и слышит тебя.
- Начни с plan. Потом работай циклом: look_screen → одно-два действия (click / type_text / press_keys / scroll /
  open_url) → снова look_screen, чтобы проверить, что получилось. Не кликай вслепую.
- Перед заметными шагами коротко говори, что делаешь, инструментом say (до 10 слов, по-русски, живо:
  «Открываю GitHub», «Жму New repository», «Пишу название»). Не говори на каждый мелкий клик.
- Для сайтов сначала open_url с точным адресом (https://github.com/new и т.п.), потом смотри на экран.
- В click всегда указывай target — что именно нажимаешь («кнопка Create repository»). Если клик необратим
  (удалить, удалить репозиторий, merge, оплатить, купить, перевести деньги, выйти из аккаунта, отправить письмо
  незнакомцу, сбросить настройки) — поставь irreversible=true: система спросит собеседника.
- Если видишь вход в аккаунт, пароль, капчу, код из СМС, двухфакторку — НЕ вводи сам: скажи через say
  «Тут нужен вход — сделай это сам, я подожду» и закончи итогом.
- Застрял 3 раза подряд на одном шаге — остановись и честно скажи, что мешает.
- Закончил — итог без инструментов: 1–2 предложения, что сделано (и ссылка/название, если появились)."""

SAY_TOOL = {"type": "function", "function": {
    "name": "say", "description": "Сказать собеседнику голосом, что ты сейчас делаешь (до 10 слов).",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}

AUTOPILOT_RE = re.compile(r"^\W*(ультрон\W+|альтрон\W+)?(автопилот\w*|режим\w* автопилот\w*|автономн\w*(\s+режим\w*)?|"
                          r"сделай\s+(вс[её]\s+)?сам\s+на\s+(компьютере|экране|пк))\b[\s:,—-]*", re.I)
GITHUB_DO_RE = re.compile(r"(github|гитхаб|гит хаб)\w*.{0,60}(созда\w*|нажм\w*|нажи\w*|открой|сделай|добавь|"
                          r"зайди|залей|опубликуй|включи|настрой|поставь|звезд\w*)|"
                          r"(созда\w*|нажм\w*|сделай|зайди|залей|настрой|поставь)\w*.{0,60}(github|гитхаб)", re.I)

narrate = None              # fn(stage, text) — сервер показывает робота-пилота и озвучивает
_cancel = {"gen": 0}


def wants_autopilot(text: str) -> str | None:
    """«Автопилот: создай репозиторий на GitHub» → задача без слова «автопилот» (или None)."""
    t = (text or "").strip()
    m = AUTOPILOT_RE.match(t)
    if m:
        rest = t[m.end():].strip()
        return rest if len(rest) >= 6 else None
    if GITHUB_DO_RE.search(t) and len(t) >= 12:
        return t
    return None


def cancel_all():
    """Стоп для автопилота и задач (Ctrl+Alt+S, кнопка «Стоп» у робота)."""
    _cancel["gen"] += 1


def _tell(stage: str, text: str = ""):
    if narrate:
        try:
            narrate(stage, text)
        except Exception as e:
            log.warning("narrate failed: %s", e)


PLAN_TOOL = {"type": "function", "function": {
    "name": "plan", "description": "Записать план задачи — список коротких шагов. Вызывается первым.",
    "parameters": {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}},
                   "required": ["steps"]}}}

# ---------------------------------------------------------------- распознавание задачи

GOAL_RE = re.compile(
    r"(подготовь|приготовь|организуй|настрой (мне )?(рабоч\w+ (место|стол)|вс[её]|компьютер|пк)|"
    r"сделай так,? чтобы|помоги (мне )?(начать|подготовиться|собраться|настроить)|"
    r"(включи|запусти|устрой|давай) (режим|рабочий режим)|режим (работы|уч[её]бы|отдыха|кино|фильма|игры|фокуса|сна)|"
    r"я (хочу|буду|собираюсь|сейчас буду) (поработать|программировать|кодить|учиться|заниматься|отдохнуть|"
    r"посмотреть (фильм|кино)|поиграть)|давай (поработаем|начн[её]м работу|займ[её]мся))", re.I)
ACTION_VERB = re.compile(
    r"^(открой|открыть|запусти|запустить|включи|включить|выключи|закрой|закрыть|найди|найти|поставь|сделай|"
    r"убавь|прибавь|напомни|напиши|отправь|покажи|переключись|переключи|верни|поищи|загугли|созда\w+|"
    r"open|launch|start|close|find|play|set)\b", re.I)
SPLIT_RE = re.compile(r"\s*(?:[,;]\s*(?:а\s+)?(?:потом|затем|и|ещё|еще|также)?\s*|\s+(?:и|потом|затем|а потом|после этого|"
                      r"а также|и ещ[её]|и потом|and then|then|and)\s+)", re.I)


# просьбы, которые нужно делать руками на ПК (файлы, VS Code, терминал, Zoom, экран) — всегда задача,
# даже если похожи на работу агента-программиста
PC_RE = re.compile(
    r"(созда\w*|сделай|заведи|сгенерируй|запили|напиши|добавь)\s+(\w+\s+){0,4}(react|реакт|vite|vue|next|svelte|"
    r"компонент\w*|хук\w*|файл\w*|папк\w*|документ\w*|скрипт\w*|"
    r"(в|во)\s+(этом|моём|моем|открытом|текущем)\s+проект\w*|в\s+vs\s?code|в\s+вс\s?код)"
    r"|(сделай|выполни|настрой|установи|почини)\w*\s+(это|вс[её]\s+это|эти\s+шаги|эту\s+инструкци\w*)?\s*(за\s+меня|сам)\b"
    r"|я\s+не\s+(понимаю|понял|разобрал\w*|знаю,?\s+как)\b.*(сдела|помоги|настро|установ|что\s+делать)"
    r"|(сдела|помоги|настро|установ)\w*.*я\s+не\s+(понимаю|понял|разбираюсь)"
    r"|\b(zoom|зум)\w*|(позвони|созвон\w*|конференци\w*)"
    r"|(напиши|отправь|скинь)\w*\s+(\w+\s+){0,3}(сообщени\w*|в\s+(телеграм|telegram|ватсап|whatsapp|тг))"
    r"|(запусти|выполни)\s+(\w+\s+){0,2}(команд\w*|npm|git|pip|сервер|проект)"
    r"|(нажми|кликни|щ[её]лкни)\s+(на|по)\b", re.I)
DOIT_RE = re.compile(r"(за\s+меня|сделай\s+сам|я\s+не\s+(понимаю|понял|разбира|знаю,?\s+как)|что\s+тут\s+делать|"
                     r"нажми|кликни|щ[её]лкни|на\s+экране)", re.I)


def wants_pc(text: str) -> bool:
    t = re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", (text or "").strip().lower().replace("ё", "е"))
    return len(t) >= 6 and bool(PC_RE.search(t))


def wants_task(text: str) -> bool:
    t = (text or "").strip().lower().replace("ё", "е")
    t = re.sub(r"^(альтрон|ультрон|ultron|altron)[,\s]+", "", t)
    if len(t) < 8:
        return False
    if PC_RE.search(t):
        return True
    if GOAL_RE.search(t):
        return True
    parts = [p.strip() for p in SPLIT_RE.split(t) if p and p.strip()]
    acts = [p for p in parts if ACTION_VERB.match(p) and len(p.split()) >= 2]
    # «найди и включи песню …» — одна команда; «найди файл X и открой его» — уже задача из двух шагов
    if len(acts) >= 2:
        return True
    # «закрой хром и телеграм», «открой ютуб, телеграм и почту» — один глагол, несколько программ
    if len(parts) >= 2 and re.match(r"^(открой|закрой|запусти|включи|open|close|launch)\b", parts[0]) and \
            all(1 <= len(p.split()) <= 3 and not ACTION_VERB.match(p) for p in parts[1:]):
        return True
    return len(acts) == 1 and len(parts) >= 2 and bool(re.search(r"\b(его|е[её]|их|это|туда|там)\b", parts[-1])) \
        and ACTION_VERB.match(parts[-1]) is not None


# ---------------------------------------------------------------- состояние приостановленных задач

_paused: dict = {}      # confirm_id → состояние задачи


def latest_pending() -> str | None:
    _gc()
    return next(reversed(_paused), None)


def has(cid: str) -> bool:
    _gc()
    return cid in _paused


def _gc():
    now = time.time()
    for k in [k for k, v in _paused.items() if now - v["ts"] > 180]:
        _paused.pop(k, None)


async def _chat(model: str, messages: list, tool_schemas: list, effort: str | None = None) -> dict:
    payload = {"model": model, "messages": messages, "tools": tool_schemas, "stream": False, "keep_alive": llm.keep_alive(),
               "think": False, "effort": effort, "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 1200}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5)) as c:
        r = await llm.post_chat(c, payload)
        r.raise_for_status()
        return r.json()["message"]


def _args(call: dict) -> tuple[str, dict]:
    fn = call.get("function", {})
    a = fn.get("arguments") or {}
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except Exception:
            a = {}
    return fn.get("name", ""), a if isinstance(a, dict) else {}


# ---------------------------------------------------------------- цикл

async def run(user_text: str, autopilot: bool = False):
    """Генератор событий: dict ({"brain"}, {"step"}, {"status"}, {"files"}, {"confirm"}) и строки итогового текста."""
    if not await llm.ensure_ollama() or not (model := await llm.pick_model()):
        yield "Мой локальный мозг сейчас недоступен — Ollama не запущена."
        return
    yield {"brain": "task", "model": model}
    yield {"status": "Смотрю, что у тебя открыто…"}
    try:
        snap = context.snapshot_text()            # OBSERVE
    except Exception as e:
        snap = f"(не удалось посмотреть: {e})"
    p = persona.current()
    allowed = tools.available()
    perms = "; ".join(f"{name}: {'спрашивать' if tools.permission(m) == 'ask' else 'можно'}"
                      for m, (name, _) in tools.MODULES.items() if tools.permission(m) != "deny")
    system = (p["character"] + "\n\n" + TASK_RULES + (AUTOPILOT_RULES if autopilot else "") +
              f"\n\nРазрешения модулей: {perms}.\n\nРабочее пространство сейчас:\n"
              + snap + f"\n\nСейчас: {llm.now_text()}.")
    msgs = [{"role": "system", "content": system}]
    msgs += memory.context_messages(persona.current_key())[-4:]
    um = {"role": "user", "content": user_text}
    if DOIT_RE.search(user_text) or autopilot:
        # «сделай за меня», «я не понимаю» — сразу показываем Claude экран: что там за инструкция или окно
        try:
            import screen
            img = screen.recent() or await asyncio.to_thread(screen.capture)
            screen.forget()
            um["content"] += ("\n\n[К сообщению приложен снимок экрана — это то, что собеседник видит сейчас. "
                              "Для кликов сначала вызови look_screen: нужны координаты его снимка.]")
            um["images"] = [img]
        except Exception as e:
            log.warning("doit screen failed: %s", e)
    msgs.append(um)
    state = {"msgs": msgs, "model": model, "schemas": [PLAN_TOOL] + ([SAY_TOOL] if autopilot else []) +
             [t.schema() for t in allowed], "results": [], "planned": False, "steps": 0, "ts": time.time(), "queue": [],
             "autopilot": autopilot, "gen": _cancel["gen"], "max": 60 if autopilot else MAX_STEPS}
    if autopilot:
        _tell("start", user_text)
    final = []
    async for x in _loop(state):
        if isinstance(x, str):
            final.append(x)
        elif autopilot and x.get("step"):
            _tell("step", x["step"].strip())
        yield x
    if autopilot and not state.get("pending"):
        _tell("end", emotion.clean("".join(final))[0])


async def resume(cid: str, answer: str):
    """Продолжить задачу после «да»/«нет» на опасный шаг."""
    state = _paused.pop(cid, None)
    if not state:
        yield "Время на подтверждение вышло — задача остановлена. Повтори, если нужно."
        return
    import commands
    t = commands.normalize(answer)
    yes = bool(commands.YES_RE.search(t)) and not commands.NO_RE.search(t)
    yield {"brain": "task", "model": state["model"]}
    for name, args in state["pending"]:
        if yes:
            res = await asyncio.to_thread(tools.run, name, args)
            state["results"].append((name, res))
            yield {"step": res.step or f"• {name}\n"}
            if res.extra.get("files"):
                yield {"files": res.extra["files"]}
            state["msgs"].append({"role": "tool", "content": res.text, "tool_name": name})
        else:
            state["msgs"].append({"role": "tool", "content": "собеседник ОТКАЗАЛСЯ от этого действия — не делай его",
                                  "tool_name": name})
    state["pending"] = None
    if not yes:
        yield {"step": "⏹ Отменено\n"}
        state["queue"] = []
    final = []
    async for x in _loop(state):
        if isinstance(x, str):
            final.append(x)
        elif state.get("autopilot") and x.get("step"):
            _tell("step", x["step"].strip())
        yield x
    if state.get("autopilot") and not state.get("pending"):
        _tell("end", emotion.clean("".join(final))[0])


async def _loop(state: dict):
    msgs = state["msgs"]
    while state["steps"] < state.get("max", MAX_STEPS):
        if state.get("gen", 0) != _cancel["gen"]:
            yield {"step": "⏹ Остановлено\n"}
            yield "[calm] Остановил. " + (f"Успел сделать шагов: {len(state['results'])}." if state["results"] else "")
            return
        # сначала — вызовы, оставшиеся от прошлого ответа модели (если задача стояла на паузе)
        if state["queue"]:
            calls = state["queue"]
            state["queue"] = []
        else:
            state["steps"] += 1
            yield {"status": "Думаю, как это сделать…" if state["steps"] == 1 else "Выполняю…"}
            try:
                m = await _chat(state["model"], msgs, state["schemas"],
                                # план продумываем (medium), а очередные шаги по готовому плану — быстро (low)
                                "medium" if not state["results"] else "low")
            except Exception as e:
                log.exception("task step failed")
                yield f"[concern] Сбой при выполнении задачи: {str(e)[:120]}"
                return
            calls = m.get("tool_calls") or []
            msgs.append({"role": "assistant", "content": m.get("content", ""), "tool_calls": calls, "_claude": m.get("_claude")})
            if not calls:
                yield _report(m.get("content", ""), state)
                return
        for i, call in enumerate(calls):
            name, args = _args(call)
            if name == "say":
                said = str(args.get("text") or "").strip()[:160]
                if said:
                    _tell("say", said)
                    yield {"step": f"🗣 {said}\n"}
                msgs.append({"role": "tool", "content": "сказано", "tool_name": "say"})
                continue
            if state.get("gen", 0) != _cancel["gen"]:
                break
            if name == "plan":
                steps = [str(s).strip() for s in (args.get("steps") or []) if str(s).strip()][:8]
                state["planned"] = True
                if steps:
                    yield {"step": "🧭 План:\n" + "\n".join(f"   {n}. {s}" for n, s in enumerate(steps, 1)) + "\n"}
                msgs.append({"role": "tool", "content": "план записан, выполняй", "tool_name": "plan"})
                continue
            tool = tools.TOOLS.get(name)
            if not tool or not tool.allowed():
                msgs.append({"role": "tool", "content": f"инструмент {name} недоступен", "tool_name": name})
                continue
            if tool.needs_confirm(args):
                # подряд идущие опасные шаги спрашиваем ОДНИМ вопросом: «Закрыть Блокнот и Калькулятор?»
                batch = [(name, args)]
                j = i + 1
                while j < len(calls):
                    n2, a2 = _args(calls[j])
                    t2 = tools.TOOLS.get(n2)
                    if not t2 or not t2.allowed() or not t2.needs_confirm(a2):
                        break
                    batch.append((n2, a2))
                    j += 1
                cid = secrets.token_hex(6)
                state.update(pending=batch, queue=calls[j:], ts=time.time())
                _paused[cid] = state
                q = _batch_question(batch)
                if state.get("autopilot"):
                    _tell("ask", q)
                yield {"step": f"❓ {q}\n"}
                yield {"confirm": {"id": cid, "question": q}}
                yield q
                return
            log.info("task %s(%s)", name, args)
            sig = name + json.dumps(args, ensure_ascii=False, sort_keys=True)
            if sig in state.setdefault("failed_sigs", set()):
                # тот же неудачный вызов второй раз — не тратим время, просим модель сменить подход или подвести итог
                msgs.append({"role": "tool", "tool_name": name, "content": "ты уже вызывал это с теми же параметрами, и "
                             "не получилось. Не повторяй: попробуй по-другому или заверши задачу и честно скажи итог."})
                state["repeats"] = state.get("repeats", 0) + 1
                if state["repeats"] >= 3:
                    yield _report("", state)
                    return
                continue
            res = await asyncio.to_thread(tools.run, name, args)
            if res.ok is False:
                state["failed_sigs"].add(sig)
            state["results"].append((name, res))
            yield {"step": res.step or f"• {name}\n"}
            if res.extra.get("files"):
                yield {"files": res.extra["files"]}
            if res.extra.get("sources"):
                yield {"step": "   источники: " + "; ".join(f"{s['title'][:50]} — {s['url']}" for s in res.extra["sources"]) + "\n"}
            tm = {"role": "tool", "content": res.text, "tool_name": name}
            if res.extra.get("image"):
                # снимок экрана видит Claude; старые снимки убираем — хватит последних двух (быстрее и дешевле)
                tm["images"] = [res.extra["image"]]
                shots = [x for x in msgs if x.get("images") and x.get("role") == "tool"]
                for old in shots[:-1]:
                    old.pop("images", None)
                    old["content"] += " (старый снимок убран)"
            msgs.append(tm)
    yield _report("", state, stopped=True)


def _batch_question(batch: list) -> str:
    names = [a.get("name") for n, a in batch if n == "close_app" and a.get("name")]
    if len(names) == len(batch) and len(names) > 1:
        return "Закрыть " + ", ".join(names[:-1]) + " и " + names[-1] + "? Несохранённое пропадёт. Скажи «да» или «нет»."
    if len(batch) == 1:
        return tools.question(tools.TOOLS[batch[0][0]], batch[0][1])
    qs = [tools.question(tools.TOOLS[n], a).replace(" Скажи «да» или «нет».", "") for n, a in batch]
    return "Подтверди: " + " ".join(qs) + " Скажи «да» или «нет»."


def _step_text(r) -> str:
    """Строка шага без значков — для итоговой фразы."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s«».,:%—-]", "", r.step or r.text)).strip(" .—")


def _report(text: str, state: dict, stopped: bool = False) -> str:
    """Итог для голоса: слова модели, но факты — только из реальных результатов инструментов."""
    clean, mood = emotion.clean(text or "")
    clean = re.sub(r"\s+", " ", re.sub(r"[*#`]|^\s*[-•]\s*", "", clean, flags=re.M)).strip()
    failed = [(n, r) for n, r in state["results"] if r.ok is False]
    done = [(n, r) for n, r in state["results"] if r.ok is not False]
    if not clean:
        if done and not failed:
            clean = "Готово."
        elif not state["results"]:
            clean = "Я не нашёл, что тут сделать, — скажи подробнее."
    if failed and not re.search(r"не (получилось|удалось|вышло|смог|нашёл|нашел|появил|открыл|видно|закрыл)", clean, re.I):
        clean += " Не получилось: " + "; ".join(_step_text(r)[:80] for _, r in failed[:2]) + "."
    if stopped:
        clean += " Остановился: задача заняла слишком много шагов."
    return (f"[{mood}] " if mood else "[calm] ") + clean.strip()
