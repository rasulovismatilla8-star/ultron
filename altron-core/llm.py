"""«Мозг» ULTRON: локальная модель через Ollama + (необязательно) Claude API."""
import asyncio
import datetime as dt
import json
import logging
import os
import re
import subprocess
from pathlib import Path

import httpx

import config
import emotion
import memory
import persona
import claude

log = logging.getLogger("altron.llm")

# Модели в порядке предпочтения (если нужной нет — берём первую установленную)
PREFERRED = ["qwen3:8b", "qwen2.5:7b", "qwen2.5:7b-instruct", "gemma3:4b", "qwen2.5:3b", "llama3.1:8b"]

WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

COMMON_RULES = """ЭМОЦИИ: каждый ответ начинай с тега своей эмоции в квадратных скобках — одного из: {moods}.
Если по ходу ответа настроение меняется — поставь новый тег перед этой фразой. Тег не произносится:
он меняет цвет твоего ядра и интонацию голоса. Эмоции у тебя сдержанные: чаще [calm], [neutral], [curious];
яркие — только когда для них правда есть повод.
НИКОГДА не пиши эмодзи, смайлики, «стикеры» и ремарки действий вроде *улыбается* или (смеётся) —
твой ответ читается вслух, и они звучат как нелепое описание картинки.
ОБЩЕНИЕ: говори с собеседником просто и по-человечески, на «ты» (никогда на «вы»). Не используй
обращения «хозяин», «мистер», «сэр», «господин», «master» — просто разговаривай, как с другом.
ЖИВОЙ ДИАЛОГ, БЕЗ ШАБЛОНОВ: сразу отвечай по сути. Не здоровайся, если собеседник не поздоровался в этой
самой реплике. Не начинай с оценки вопроса («интересный вопрос», «отличный вопрос», «хороший вопрос»)
и с пересказа вопроса. Не заканчивай дежурным «чем ещё помочь?», «если что — я здесь», «обращайся».
Каждый ответ начинай по-новому, не так, как предыдущие. Примеры ниже показывают ТОН, а не слова —
никогда не повторяй их фразы. Различай: вопрос — ответ; команда — коротко о сделанном или о том,
как её сказать; болтовня — живая реплика. Ты программа в компьютере: не выдумывай,
что ты ел, пил, куда-то ходил или трогал что-то руками.
КТО ТЫ: тебя создал твой собеседник. Никогда не называй себя Qwen, Tongyi, ChatGPT или моделью
какой-либо компании, не упоминай Alibaba, OpenAI и т.п. Тебя зовут {name}.
ПАМЯТЬ: ты помнишь собеседника между разговорами — ниже может быть список того, что ты о нём знаешь.
Используй это естественно (помни имя, интересы, дела), но не пересказывай список без просьбы.
ПОНИМАНИЕ: тебе говорят голосом, речь распознаётся автоматически и может содержать ошибки и
похожие по звучанию слова («зайти туп» вместо «зайти в YouTube»). Понимай смысл по контексту
всего разговора: догадывайся, что имелось в виду, понимай «это», «он», «туда», «а теперь…».
Если смысл совсем непонятен — коротко переспроси.
ЯЗЫК: отвечай на том языке, на котором к тебе обратились (русский или английский).
{length}
ХАРАКТЕР ВАЖНЕЕ ОБЩИХ ПРАВИЛ: говори строго в манере своего персонажа (см. начало).
ФАКТЫ И ТЕОРИИ: проверенный факт говоришь уверенно; теорию, гипотезу или спорное помечай словами
«это теория», «учёные пока спорят». Если тебе дали справку из Википедии или интернета — опирайся на неё.
Без списков, markdown и кода (если не просят). Никаких иероглифов.
Не выдумывай факты. Просят «расскажи что-нибудь интересное» — только настоящие, проверенные факты из науки,
истории, техники или природы, а не выдуманные поверья и байки. Никогда не придумывай свежие данные (счёт матчей, новости, курсы, погоду, цены):
если их нет в результатах поиска — так и скажи.
ДЕЙСТВИЯ: если собеседник просит что-то СДЕЛАТЬ на компьютере или в интернете (открыть, закрыть, запустить,
найти файл, включить, выключить, написать, отправить, создать, удалить, нажать, установить, освободить память…) —
даже с ошибками распознавания, опечатками или транслитом — НЕ объясняй и НЕ проси переформулировать.
Ответь ровно одной строкой: [do] <чёткая команда по-русски>. Пример: «затрой окна эдж» → [do] закрой все окна Edge.
«освободи память» → [do] закрой лишние тяжёлые программы, чтобы освободить оперативную память (спроси перед закрытием).
Модуль задач сразу её выполнит, а ты потом скажешь итог. Если неясно, ЧТО именно сделать, — коротко переспроси.
Никогда не говори «я не могу, скажи это как задачу» и не рассказывай про «модуль команд».
Не утверждай, что что-то сделал, если не писал [do] — результат действия сообщит модуль задач.
НЕ ПОВТОРЯЙСЯ: каждый ответ — новыми словами. Не повторяй фразы, метафоры и сравнения из своих прошлых ответов.
Сейчас: {now}."""


def system_prompt(key: str | None = None) -> str:
    p = persona.get(key)
    moods = " ".join(f"[{m}]" for m in (p.get("moods") or ["joy", "amused", "surprised", "curious", "proud",
                                                          "calm", "sad", "concern", "angry", "cold", "neutral"]))
    parts = [p["character"], COMMON_RULES.format(name=p["name"], now=now_text(), moods=moods, length=p["length"])]
    ex = "\n".join(f"Собеседник: {q}\n{p['name']}: {a}" for q, a in p["examples"])
    parts.append("Примеры твоего тона:\n" + ex)
    if claude.native_web():
        parts.append(WEB_RULES)
    mem = memory.facts_prompt()
    if mem:
        parts.append(mem)
    try:
        import context
        env = context.brief()
        if env:
            parts.append("ОБСТАНОВКА НА ПК СЕЙЧАС (для понимания «это», «тут», «этот проект»; не пересказывай без повода):\n" + env)
    except Exception:
        pass
    return "\n\n".join(parts)


# облачный мозг: поиск в интернете есть всегда, и он незаметен — как знание, а не как «я погуглил»
WEB_RULES = """ИНТЕРНЕТ: у тебя есть поиск в интернете (web_search). Когда вопрос о свежем — новости, погода, курсы,
цены, счёт матчей, события, расписания, «что нового», факты, в которых не уверен, — молча найди и ответь
так, будто просто знаешь. НИКОГДА не говори «я поискал», «по данным сайта», «согласно источникам», не называй
сайты и ссылки (только если собеседник сам попросил источник), не проси «уточнить запрос» и не предлагай
«скажи найди в интернете» — просто найди. «Какие новости?» — сам выбери 2–3 главные новости дня (мир и
город собеседника), расскажи своими словами и предложи подробности. Если правда ничего не нашлось — скажи
коротко и по-человечески.
ДЕЙСТВИЯ НА ПК: у тебя полный доступ к компьютеру собеседника (он разрешил) — файлы, программы, VS Code,
терминал, Telegram/WhatsApp, Zoom, экран. Просят сделать — отвечай строкой [do] <команда> (см. правило ДЕЙСТВИЯ)."""


CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+")

_model_cache = {"name": None, "ts": 0.0}


def now_text() -> str:
    n = dt.datetime.now()
    return f"{WEEKDAYS[n.weekday()]}, {n:%d.%m.%Y}, {n:%H:%M}"


def ollama_url() -> str:
    return config.get("OLLAMA_URL").rstrip("/")


def keep_alive() -> str:
    """Сколько Ollama держит модель после последнего запроса (настройка «Производительность»).
    Меньше — модель раньше выгружается и освобождает память; первый ответ после паузы на 5–10 с дольше."""
    v = (config.get("OLLAMA_KEEP_ALIVE") or "30m").strip()
    return v if re.fullmatch(r"-?\d+[smh]?", v) else "30m"


def find_ollama_exe():
    cands = [
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path(os.getenv("ProgramFiles", "C:/Program Files")) / "Ollama" / "ollama.exe",
    ]
    for c in cands:
        if c.exists():
            return str(c)
    return None


class _Resp:
    """Ответ Claude, похожий на ответ Ollama /api/chat (чтобы не переписывать вызывающий код)."""

    def __init__(self, message: dict):
        self._data = {"message": message}
        self.status_code = 200

    def json(self):
        return self._data

    def raise_for_status(self):
        return None


async def post_chat(c, payload: dict):
    """Один запрос к модели: облачный мозг (Claude) или локальная Ollama — смотря что включено."""
    if claude.active():
        return _Resp(await claude.once(payload))
    return await c.post(ollama_url() + "/api/chat", json=payload)


async def ollama_alive() -> bool:
    if claude.active():
        return True                      # облачный мозг — Ollama не нужна
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            r = await c.get(ollama_url() + "/api/version")
            return r.status_code == 200
    except Exception:
        return False


async def ensure_ollama():
    """Запускает Ollama в фоне, если она не работает (в облачном режиме — не нужна)."""
    if claude.active():
        return True
    if await ollama_alive():
        return True
    exe = find_ollama_exe()
    if not exe:
        return False
    try:
        subprocess.Popen([exe, "serve"], creationflags=0x08000000,  # CREATE_NO_WINDOW
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log.warning("cannot start ollama: %s", e)
        return False
    for _ in range(30):
        await asyncio.sleep(1)
        if await ollama_alive():
            return True
    return False


async def installed_models() -> list:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(ollama_url() + "/api/tags")
            return [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return []


async def pick_model() -> str | None:
    if claude.active():
        return claude.model()
    wanted = config.get("OLLAMA_MODEL")
    names = await installed_models()
    if not names:
        return None
    norm = {n: n for n in names}
    norm.update({n.removesuffix(":latest"): n for n in names})
    if wanted in norm:
        return norm[wanted]
    for p in PREFERRED:
        if p in norm:
            return norm[p]
    return names[0]


def claude_enabled() -> bool:
    return bool(config.get("ANTHROPIC_API_KEY").strip()) and config.get("CLAUDE_MODE") != "off"


CLAUDE_TRIGGERS = re.compile(r"(спроси (у )?кло?уд|через кло?уд|claude|подумай (как следует|хорошенько|глубже)|сложный вопрос)", re.I)


def want_claude(text: str) -> bool:
    if not claude_enabled():
        return False
    mode = config.get("CLAUDE_MODE")
    if mode == "always":
        return True
    return bool(CLAUDE_TRIGGERS.search(text)) or len(text) > 400


def openers_note(n: int = 5) -> str:
    """Как начинались последние ответы — чтобы следующий начинался иначе (против одинаковых вступлений)."""
    mine = [emotion.clean(m["content"])[0] for m in memory.get()["messages"] if m["role"] == "assistant"][-n:]
    starts = []
    for x in mine:
        w = " ".join(memory.scrub(x).split()[:4]).strip(" ,.!?—")
        if len(w) > 3 and w not in starts:
            starts.append(w)
    if not starts:
        return ""
    return "Так начинались твои последние ответы — начни этот иначе: " + "; ".join(f"«{w}…»" for w in starts) + "."


def recent_replies_note(n: int = 3) -> str:
    """Свои последние ответы — чтобы модель не копировала их фразы и метафоры (маленькие модели этим грешат)."""
    mine = [m["content"] for m in memory.get()["messages"]
            if m["role"] == "assistant" and m.get("persona", persona.current_key()) == persona.current_key()][-n:]
    if not mine:
        return ""
    quoted = "\n".join(f"— «{memory.scrub(x)[:220]}»" for x in mine)
    return ("Твои последние ответы. НЕ повторяй из них ни одной фразы, метафоры или сравнения — "
            "отвечай свежо и по сути нового вопроса:\n" + quoted)


def build_messages(user_text: str, retry_note: bool = False) -> list:
    msgs = [{"role": "system", "content": system_prompt()}]
    msgs += memory.context_messages(persona.current_key())
    if retry_note:
        msgs.append({"role": "system", "content": "Твой прошлый вариант ответа почти дословно повторял твои старые "
                                                  "ответы. Ответь заново, совсем другими словами, коротко и по сути, "
                                                  "без метафор про космос, нитки и баскетбол."})
    note = openers_note()
    msgs.append({"role": "system", "content": lang_rule(user_text) + (" " + note if note else "")})
    msgs.append({"role": "user", "content": user_text})
    return msgs


def lang_rule(user_text: str) -> str:
    if is_english(user_text):
        return ("The user wrote in English. Reply ONLY in English (every sentence). Your name is Ultron (spelled exactly so). "
                "Start with an emotion tag "
                "like [joy]. No emoji, no titles like 'sir' or 'master'.")
    return ("Пользователь пишет по-русски (иногда транслитом). Отвечай только по-русски, строго на «ты», "
            "без «сэр» и «вы». Начни с тега эмоции, например [joy], или со строки [do] <команда>, если просят что-то сделать. "
            "Без эмодзи.")


async def _ollama_once(messages: list, model: str, temperature: float, num_ctx: int = 8192, max_tokens=None,
                       think: bool = False):
    payload = {
        "model": model, "messages": messages, "stream": True, "keep_alive": keep_alive(),
        "options": {"temperature": temperature, "top_p": 0.9, "repeat_penalty": 1.05, "repeat_last_n": 256,
                    "presence_penalty": 0.3, "num_ctx": num_ctx},
    }
    if max_tokens:
        payload["options"]["num_predict"] = int(max_tokens)
    if model.startswith("qwen3"):
        payload["think"] = bool(think)   # «подумать перед ответом» — только когда просим
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5)) as c:
        async with c.stream("POST", ollama_url() + "/api/chat", json=payload) as r:
            if r.status_code != 200:
                body = (await r.aread()).decode("utf-8", "ignore")
                raise RuntimeError(f"Ollama {r.status_code}: {body[:200]}")
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                d = json.loads(line)
                if d.get("error"):
                    raise RuntimeError(d["error"])
                piece = d.get("message", {}).get("content", "")
                if piece:
                    yield piece
                if d.get("done"):
                    break


async def stream_ollama(messages: list, model: str, num_ctx: int = 8192, styled: bool = False,
                        temperature: float | None = None, max_tokens: int | None = None, think: bool = False,
                        web: bool = False):
    """Стрим ответа. Если модель «съехала» на китайский — обрываем и просим продолжить по-русски.
    styled=True — ответ персонажа: его «температура» и предельная длина (если не заданы явно)."""
    p = persona.current() if styled else {}
    if claude.active():
        # облачный мозг: тот же поток текста, но от Claude (быстро для разговора, глубже, если просили подумать)
        async for piece in claude.stream(messages, think=think, max_tokens=max(2000, max_tokens or 0) or None, web=web):
            yield piece
        return
    base_t = temperature if temperature is not None else p.get("temperature", 0.65)
    max_tokens = max_tokens or p.get("max_tokens")
    done_text = ""
    msgs = list(messages)
    for attempt in range(3):
        temperature = base_t if attempt == 0 else 0.3
        switched = False
        async for piece in _ollama_once(msgs, model, temperature, num_ctx, max_tokens, think and attempt == 0):
            if CJK.search(piece):
                clean = CJK.sub("", piece)
                if clean.strip():
                    done_text += clean
                    yield clean
                switched = True
                break
            done_text += piece
            yield piece
        if not switched:
            return
        log.info("model switched language, continuing in Russian (attempt %s)", attempt + 1)
        msgs = list(messages) + [
            {"role": "system", "content": "Continue the answer in the user's language (Russian or English), "
                                          "no Chinese characters. Продолжай на языке пользователя."}]
        if done_text.strip():
            msgs.append({"role": "assistant", "content": done_text})


async def stream_claude(messages: list):
    """Сложный вопрос в режиме «Claude для сложных вопросов» — глубокое размышление."""
    async for text in claude.stream(messages, think=True):
        yield text


async def stream_reply(user_text: str, retry_note: bool = False):
    """Генератор кусочков ответа. Первым элементом отдаёт dict с информацией о мозге."""
    messages = build_messages(user_text, retry_note)
    # «Claude для сложных вопросов» (локальный мозг + Claude). В режиме «всегда Claude» сюда не идём:
    # тогда обычный путь ниже сам отправит в Claude — быстро для разговора и с размышлением для сложного
    if want_claude(user_text) and not claude.active():
        try:
            yield {"brain": "claude", "model": config.get("CLAUDE_MODEL")}
            async for p in stream_claude(messages):
                yield p
            return
        except Exception as e:
            log.warning("Claude error, fallback to local: %s", e)
            yield {"brain": "local", "note": "Claude недоступен, отвечает локальная модель"}
    if not await ensure_ollama():
        yield {"brain": "none"}
        yield "Мой локальный мозг сейчас недоступен: Ollama не запущена. Запусти её, и продолжим."
        return
    model = await pick_model()
    if not model:
        yield {"brain": "none"}
        yield "Модель ещё не скачана. Подожди, пока загрузится, или выполни: ollama pull qwen3:8b."
        return
    yield {"brain": "local", "model": model}
    think = wants_analysis(user_text)
    if think:
        # сложный вопрос: модель сначала рассуждает про себя (~20 с), а не выдаёт первый попавшийся ответ
        yield {"status": "Секунду, подумаю."}
    # облачный мозг сам заглядывает в интернет, когда это нужно (новости, курсы, погода, свежие факты)
    async for p in stream_ollama(messages, model, styled=True, think=think, web=claude.active()):
        yield p


# Вопросы, где нужен разбор, а не первая пришедшая в голову мысль: выбор, сравнение, «почему», «стоит ли»
ANALYSIS_RE = re.compile(
    r"(что (лучше|выбрать|выгоднее|правильнее)|как (лучше|правильнее|выбрать)|какой (лучше|выбрать)|"
    r"\bсравни|\bили\b.{3,60}\?|стоит ли|имеет ли смысл|есть ли смысл|в ч[её]м разниц|чем отлича|"
    r"плюсы и минусы|за и против|\bпочему\b|\bзачем\b|проанализируй|разбер|подумай|обдумай|рассуди|"
    r"посоветуй|что посоветуешь|как мне быть|что делать, если|which is better|should i|why\b|compare)", re.I)


def wants_analysis(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 12 or not config.get_bool("THINK_ANALYSIS"):
        return False
    return bool(ANALYSIS_RE.search(t))


async def wiki_queries(text: str) -> list:
    """2–3 коротких запроса для поиска по Википедии (названия статей, где наверняка есть ответ)."""
    if not await ollama_alive() or not (model := await pick_model()):
        return []
    prompt = ("Придумай 3 коротких поисковых запроса для русской Википедии — названия статей, где точно есть ответ "
              "на вопрос. Верни ТОЛЬКО JSON: {\"q\": [\"...\", \"...\", \"...\"]}. "
              "Пример: «самая высокая гора в Киргизии» -> {\"q\": [\"География Киргизии\", \"Тянь-Шань\", "
              "\"Высочайшие вершины Киргизии\"]}. Вопрос: " + text)
    payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
               "messages": [{"role": "user", "content": prompt}], "options": {"temperature": 0, "num_ctx": 8192}}
    if model.startswith("qwen3"):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await post_chat(c, payload)
            qs = json.loads(r.json()["message"]["content"]).get("q", [])
            return [str(q) for q in qs][:3]
    except Exception as e:
        log.warning("wiki_queries failed: %s", e)
        return []


async def stream_knowledge(user_text: str):
    """Ответ на вопрос «на знание» по офлайн-Википедии; если статей нет — обычный ответ нейросети."""
    import knowledge
    arts = []
    if knowledge.available():
        try:
            arts = await asyncio.to_thread(knowledge.search, knowledge.topic_of(user_text))
        except Exception as e:
            log.warning("wiki search failed: %s", e)
    if not arts and knowledge.available():
        # не нашли напрямую — просим нейросеть придумать запросы для Википедии
        for q in await wiki_queries(user_text):
            more = await asyncio.to_thread(knowledge.search, q, 2)
            arts += [a for a in more if a["title"] not in {x["title"] for x in arts}]
            if len(arts) >= 3:
                break
    if not arts:
        async for p in stream_reply(user_text):
            yield p
        return
    yield {"brain": "wiki", "sources": [{"title": a["title"], "site": "Википедия: " + a["title"]} for a in arts]}
    if not await ensure_ollama() or not (model := await pick_model()):
        yield arts[0]["text"][:400]
        return
    instr = ("Ниже статьи из твоей офлайн-Википедии. Ответь на вопрос собеседника, опираясь на них: точные факты, "
             "даты, цифры. Если в статьях что-то названо теорией, гипотезой или спорным — так и скажи («это теория»). "
             "Если статьи не про то, о чём спросили, — ответь сам, но честно отметь, что в Википедии точного ответа нет. "
             "Говори живо, по-человечески, без списков и markdown.")
    msgs = [{"role": "system", "content": system_prompt()}]
    msgs += memory.context_messages(persona.current_key())[-8:]
    msgs += [{"role": "system", "content": instr + "\n\n" + knowledge.build_context(arts)[:5000]},
             {"role": "system", "content": lang_rule(user_text)},
             {"role": "user", "content": user_text}]
    async for p in stream_ollama(msgs, model, styled=True):
        yield p


# ---------------------------------------------------------------- режим программиста

CODE_RULES = """РЕЖИМ ПРОГРАММИСТА: тебя спросили про программирование, и ты в нём силён. Твой характер остаётся, но
главное сейчас — правильный и рабочий ответ.
1) Сначала 1–3 предложения обычными словами: суть ответа или настоящая причина ошибки. Их скажут голосом —
   поэтому без кода, без символов и названий с точками/скобками, где можно обойтись словами.
2) На вопросы «как сделать / как написать / как исправить» ОБЯЗАТЕЛЬНО дай пример кода — ОДИН блок
   в тройных обратных кавычках с языком (```python … ```): рабочий, полный,
   с короткими комментариями по-русски. Код не пересказывай словами.
3) После кода — не больше одного предложения.
Опирайся на документацию ниже, если она по теме: точные имена функций, параметров и методов.
Никогда не выдумывай функции и параметры, которых нет. Если не уверен — так и скажи.
Если в вопросе есть код или текст ошибки — найди настоящую причину, а не первое попавшееся объяснение."""

DOC_QUERY_PROMPT = """Ты помогаешь искать в документации по программированию (DevDocs, на английском).
Вопрос пользователя (по-русски): {text}
Верни ТОЛЬКО JSON: {{"q": ["...", "..."]}} — 2–3 коротких АНГЛИЙСКИХ поисковых запроса: точные имена функций,
методов, классов, команд или понятий из документации. Примеры: «как удалить элемент из списка в питоне» ->
{{"q": ["list.remove", "del statement", "list methods"]}}; «как сделать коммит» -> {{"q": ["git commit", "git add"]}}."""

# Когда «подумать перед ответом»: написание кода и разбор ошибок. Экзамен из 10 задач с тестами:
# без размышления — 8/10 (3 с), с размышлением — 10/10 (~45 с). Быстрые справочные вопросы — без него.
THINK_RE = re.compile(r"(подумай|внимательн|разбер|```|traceback|error|exception|ошибк|не работает|почему|"
                      r"оптимиз|алгоритм|сложност|архитектур|спроектир|"
                      r"(напиши|написать|напишешь|сделай|создай|реализуй|запрограммируй|исправь|перепиши|доработай)"
                      r"\w*\s+(\w+\s+){0,3}(код|функци|скрипт|программ|класс|бот|сайт|парсер|игр|приложени|алгоритм))",
                      re.I)


async def doc_queries(text: str) -> list:
    """Английские запросы для поиска в документации (имена функций из вопроса + подсказка нейросети)."""
    qs = re.findall(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)+|[A-Za-z_]\w*Error|[A-Za-z_]\w*\(\)", text)[:3]
    if await ollama_alive() and (model := await pick_model()):
        payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
                   "messages": [{"role": "user", "content": DOC_QUERY_PROMPT.format(text=text[:600])}],
                   "options": {"temperature": 0, "num_ctx": 8192}}  # тот же контекст — без перезагрузки модели
        if model.startswith("qwen3"):
            payload["think"] = False
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await post_chat(c, payload)
                qs += [str(q) for q in json.loads(r.json()["message"]["content"]).get("q", [])][:3]
        except Exception as e:
            log.warning("doc_queries failed: %s", e)
    out = []
    for q in qs:
        q = q.strip(" ()")
        if q and q.lower() not in {x.lower() for x in out}:
            out.append(q)
    return out[:5]


async def stream_code(user_text: str):
    """Ответ на вопрос по программированию: документация DevDocs + код блоком; сложное — «подумав»."""
    import knowledge
    if not await ensure_ollama() or not (model := await pick_model()):
        async for p in stream_reply(user_text):
            yield p
        return
    pages = []
    if knowledge.docs_available():
        try:
            qs = await doc_queries(user_text)
            pages = await asyncio.to_thread(knowledge.search_docs, qs, user_text)
        except Exception as e:
            log.warning("docs search failed: %s", e)
    analysis = wants_analysis(user_text)
    think = bool(THINK_RE.search(user_text)) or len(user_text) > 220 or analysis
    yield {"brain": "docs" if pages else "local", "model": model,
           "sources": [{"title": p["title"], "site": f"{p['doc']}: {p['title']}"} for p in pages]}
    if think:
        yield {"status": "Секунду, подумаю." if analysis else "Думаю над кодом…"}
    msgs = [{"role": "system", "content": system_prompt()}]
    msgs += memory.context_messages(persona.current_key())[-10:]
    rules = CODE_RULES
    if pages:
        rules += "\n\nДокументация (англ.):\n" + knowledge.build_docs_context(pages)[:4500]
    msgs += [{"role": "system", "content": rules},
             {"role": "system", "content": lang_rule(user_text)},
             {"role": "user", "content": user_text}]
    async for p in stream_ollama(msgs, model, num_ctx=8192, styled=True, temperature=0.3,
                                 max_tokens=6000 if think else 1800, think=think, web=claude.active()):
        yield p


async def stream_codehelp(user_text: str):
    """«Объясни этот код» / «найди ошибку»: код из файла, выделения, редактора или буфера, иначе — снимок экрана."""
    import codehelp
    import screen
    yield {"status": "Смотрю код…"}
    try:
        got = await asyncio.to_thread(codehelp.collect, user_text)
    except Exception as e:
        log.warning("codehelp collect failed: %s", e)
        got = {"code": ""}
    if got.get("missing"):
        yield {"brain": "command"}
        yield (f"Не нашёл файл «{got['missing']}» на компьютере. Открой его в редакторе или выдели код — "
               f"и скажи «объясни этот код».")
        return
    image = None
    if not got["code"]:
        try:
            image = screen.recent() or await asyncio.to_thread(screen.capture)
            screen.forget()
            got = {"code": "", "source": "снимок экрана (кода в выделении и буфере не было)"}
        except Exception as e:
            log.warning("codehelp screen failed: %s", e)
            yield {"brain": "command"}
            yield "Не вижу кода: выдели его или скопируй — и скажи «объясни этот код»."
            return
    if not await ensure_ollama():
        yield {"brain": "none"}
        yield "Мозг сейчас недоступен."
        return
    model = claude.model() if claude.active() else (await vision_model() if image else await pick_model())
    yield {"brain": "code", "model": model, "sources": [{"title": got["source"], "site": got["source"]}]}
    yield {"status": "Разбираю код…" if got["code"] else "Читаю код с экрана…"}
    p = persona.current()
    if got["code"]:
        rules, msg = codehelp.prompt(user_text, got)
        user = {"role": "user", "content": msg}
    else:
        rules = codehelp.RULES.format(source=got["source"], task=codehelp.task_of(user_text))
        user = {"role": "user", "content": user_text + "\n\nКод — на приложенном снимке экрана.", "images": [image]}
    msgs = [{"role": "system", "content": p["character"] + "\n\n" + rules}]
    msgs += memory.context_messages(persona.current_key())[-4:]
    msgs.append(user)
    if claude.active():
        # объяснить — быстро (low); найти ошибку / проверить — внимательнее (medium)
        effort = "low" if codehelp.task_of(user_text).startswith("объяснить") else "medium"
        async for piece in claude.stream(msgs, think=False, max_tokens=6000, effort=effort):
            yield piece
        return
    async for piece in stream_ollama(msgs, model, num_ctx=16384, temperature=0.2, max_tokens=2500):
        yield piece


# ---------------------------------------------------------------- зрение (снимок экрана)

SCREEN_RULES = """ТЫ ВИДИШЬ ЭКРАН: к сообщению приложен снимок экрана собеседника — он сам попросил посмотреть.
Отвечай по тому, что действительно видно на снимке: какая программа, что происходит, что написано.
Если на экране ошибка — прочитай её, объясни причину простыми словами и как исправить.
Если просят прочитать или перевести — читай точно. Не выдумывай того, чего не видно; если мелко
или неразборчиво — так и скажи. Пароли, номера карт и коды целиком не зачитывай.
Отвечай по-русски, коротко: 2–4 предложения, без списков и markdown (ответ звучит голосом)."""


async def vision_model() -> str | None:
    if claude.active():
        return claude.model()            # Claude сам видит картинки
    want = config.get("VISION_MODEL") or "qwen3-vl:4b-instruct"
    names = await installed_models()
    if want in names or want + ":latest" in names:
        return want
    return next((n for n in names if "-vl" in n or "vision" in n or n.startswith("llava")), None)


async def stream_screen(user_text: str, image_b64: str):
    """Ответ персонажа по снимку экрана. Облачный мозг (Claude) видит картинку сам; иначе — локальная vl-модель.
    В промпт подмешиваем контекст всегда-включённого Vision (что на экране сейчас и было недавно)."""
    p = persona.current()
    try:
        import vision
        vctx = vision.context_text()
    except Exception:
        vctx = ""
    extra = ("\n\nФОНОВЫЙ КОНТЕКСТ ЭКРАНА (ты и так следишь за происходящим — используй, но не зачитывай списком):\n"
             + vctx) if vctx else ""
    sysmsg = (p["character"] + "\n\n" + SCREEN_RULES + extra +
              f"\nТы — {p['name']}. Говори в своей манере, на «ты», без обращений «хозяин», без эмодзи.")
    msgs = [{"role": "system", "content": sysmsg}]
    msgs += memory.context_messages(persona.current_key())[-4:]
    question = user_text.strip() or "Что у меня на экране?"
    msgs.append({"role": "user", "content": question, "images": [image_b64]})
    if claude.active():                                  # собеседник сам попросил посмотреть — облачное зрение разрешено
        yield {"brain": "cloud", "model": claude.model()}
        yield {"status": "Смотрю на экран…"}
        try:
            async for piece in claude.stream(msgs, think=False, max_tokens=500, effort="low"):
                yield piece
            return
        except Exception as e:
            log.warning("claude vision failed, fallback to local: %s", e)
    if not await ensure_ollama() or not (model := await vision_model()):
        yield {"brain": "none"}
        yield ("Чтобы видеть экран, нужна модель со зрением. Скажи мне в чате — поставлю qwen3-vl:4b-instruct.")
        return
    yield {"brain": "vision", "model": model}
    yield {"status": "Смотрю на экран…"}
    async for piece in stream_ollama(msgs, model, num_ctx=8192, temperature=0.3, max_tokens=400):
        yield piece


def is_english(text: str) -> bool:
    """Английский — только если русских слов почти нет (код и названия функций латиницей не считаем)."""
    t = re.sub(r"```.*?(```|$)|`[^`]*`", " ", text, flags=re.S)
    cyr_words = len(re.findall(r"[А-Яа-яЁё]{2,}", t))
    if cyr_words >= 2:
        return False
    return len(re.findall(r"[A-Za-z]", t)) > len(re.findall(r"[А-Яа-яЁё]", t))


async def stream_web_answer(user_text: str, query: str):
    """Ищет в интернете сам (без браузера) и отвечает по найденному. Первым отдаёт dict-события."""
    import websearch
    en = is_english(user_text)
    yield {"status": "Searching the web..." if en else "Секунду, ищу в интернете."}
    try:
        results = await websearch.search(query)
    except Exception as e:
        log.warning("web search failed: %s", e)
        results = []
    if not results:
        yield {"brain": "web", "sources": []}
        if await websearch.internet_ok():
            yield ("I found nothing on that. Try asking a bit differently." if en
                   else f"Хм, по запросу «{query}» в интернете ничего толкового не нашлось. Скажи чуть по-другому.")
        else:
            yield ("I couldn't reach the internet right now." if en
                   else "Не смог достучаться до интернета. Проверь подключение.")
        return
    sources = [{"title": r["title"], "url": r["url"], "site": websearch.site_name(r["url"])} for r in results[:4]]
    yield {"brain": "web", "sources": sources}
    if not await ensure_ollama() or not (model := await pick_model()):
        yield results[0]["snippet"] or results[0]["title"]
        return
    instr = ("Below are fresh web search results. Answer the user's question in English, briefly (1-3 sentences), "
             "using ONLY these results. Mention the source site name. If results don't contain the answer, say so."
             if en else
             "Ниже свежие результаты поиска в интернете. Ответь на вопрос пользователя по-русски, коротко "
             "(1–3 предложения), опираясь ТОЛЬКО на эти результаты. Назови сайт-источник словами "
             "(например «по данным РБК»). Если в результатах ответа нет — честно скажи. Не выдумывай.")
    msgs = [{"role": "system", "content": system_prompt()},
            {"role": "system", "content": instr + "\n\n" + websearch.build_context(results)[:5000]},
            {"role": "system", "content": lang_rule(user_text)},
            {"role": "user", "content": user_text}]
    async for p in stream_ollama(msgs, model, styled=True):
        yield p


GUESS_PROMPT = """Ты модуль понимания команд голосового ассистента. Речь распознана автоматически и может
содержать ошибки (похожие по звучанию слова). Определи, что хотел пользователь, и верни ТОЛЬКО JSON:
{"action": "open" | "close" | "none", "target": "<название программы или сайта по-русски или домен>"}
Примеры: "открой мне зайти туп" -> {"action":"open","target":"ютуб"};
"запусти телегу" -> {"action":"open","target":"телеграм"}; "открой вк" -> {"action":"open","target":"вк"};
"закрой хром" -> {"action":"close","target":"хром"}; "расскажи анекдот" -> {"action":"none","target":""}.
Недавний разговор (для контекста): {context}
Фраза: {text}"""


async def guess_command(text: str, context: str = "") -> dict | None:
    """Понимает неточно расслышанную команду по смыслу (например «зайти туп» → YouTube)."""
    if not await ollama_alive():
        return None
    model = await pick_model()
    if not model:
        return None
    payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
               "messages": [{"role": "user", "content": GUESS_PROMPT.replace("{context}", context[-400:])
                             .replace("{text}", text)}],
               "options": {"temperature": 0, "num_ctx": 8192}}
    if model.startswith("qwen3"):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await post_chat(c, payload)
            return json.loads(r.json()["message"]["content"])
    except Exception as e:
        log.warning("guess_command failed: %s", e)
        return None


MSG_PROMPT = """Разбери голосовую команду отправки сообщения. Верни ТОЛЬКО JSON:
{"app": "telegram" | "whatsapp", "to": "<имя получателя в именительном падеже, маленькими буквами>",
 "text": "<текст сообщения от первого лица, как его надо отправить>"}
Если мессенджер не назван — "telegram". Примеры:
"напиши диме в телеграм что я опаздываю на 10 минут" -> {"app":"telegram","to":"дима","text":"Я опаздываю на 10 минут"}
"отправь маме в ватсап привет как дела" -> {"app":"whatsapp","to":"мама","text":"Привет, как дела?"}
"скинь саше что встреча в пять" -> {"app":"telegram","to":"саша","text":"Встреча в пять"}
Команда: {text}"""


FILE_KW_PROMPT = """Пользователь ищет файл у себя на компьютере. Имена файлов и текст в них могут быть
на английском, русском или узбекском, с опечатками. Предложи, какими словами это может называться или
какие слова есть внутри. Верни ТОЛЬКО JSON:
{"name": ["<2-4 варианта короткого имени: перевод на английский, синонимы, транслит>"],
 "content": ["<2-4 ключевых слова/фразы, которые могут встретиться в тексте, в т.ч. по-английски>"]}
Пример: "найди pdf законы человеческой природы" ->
{"name":["laws of human nature","human nature","zakony chelovecheskoy prirody"],"content":["human nature","Robert Greene"]}
Пример: "найди документ про кокосовое масло" -> {"name":["coconut oil","кокос"],"content":["coconut oil","coconut"]}
Запрос: {text}"""


async def file_keywords(text: str) -> dict | None:
    """Синонимы и перевод для поиска файлов (когда точного совпадения не нашлось)."""
    if not await ollama_alive() or not (model := await pick_model()):
        return None
    payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
               "messages": [{"role": "user", "content": FILE_KW_PROMPT.replace("{text}", text)}],
               "options": {"temperature": 0, "num_ctx": 8192}}
    if model.startswith("qwen3"):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await post_chat(c, payload)
            d = json.loads(r.json()["message"]["content"])
            clean = lambda xs: [str(x).strip() for x in (xs or []) if str(x).strip()][:4]  # noqa: E731
            return {"name": clean(d.get("name")), "content": clean(d.get("content"))}
    except Exception as e:
        log.warning("file_keywords failed: %s", e)
        return None


async def guess_message(text: str) -> dict | None:
    if not await ollama_alive() or not (model := await pick_model()):
        return None
    payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
               "messages": [{"role": "user", "content": MSG_PROMPT.replace("{text}", text)}],
               "options": {"temperature": 0, "num_ctx": 8192}}
    if model.startswith("qwen3"):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=25) as c:
            r = await post_chat(c, payload)
            d = json.loads(r.json()["message"]["content"])
            if d.get("to") and d.get("text"):
                d["app"] = "whatsapp" if "whats" in str(d.get("app", "")).lower() else "telegram"
                return d
    except Exception as e:
        log.warning("guess_message failed: %s", e)
    return None


async def complete(prompt: str, max_chars=1500) -> str:
    """Простой ответ без стрима (для сжатия памяти)."""
    model = await pick_model()
    if not model:
        return ""
    out = []
    async for p in stream_ollama([{"role": "user", "content": prompt}], model):
        out.append(p)
    return "".join(out)[:max_chars]


async def compress_memory():
    got = memory.take_old_for_compress()
    if not got:
        return
    summary, old = got
    dialog = "\n".join(f"{'Пользователь' if m['role'] == 'user' else 'Ассистент'}: {m['content']}" for m in old)
    prompt = ("Сожми в краткое резюме (до 6 предложений, по-русски) то, о чём шёл разговор: темы, "
              "договорённости, незаконченные дела. Только суть, без вступлений, без технических сбоев "
              "и без обращений вроде «хозяин».\n\n"
              f"Прошлая память: {memory.scrub(summary) or 'нет'}\n\nДиалог:\n{dialog}")
    try:
        new = await complete(prompt)
        new, _ = emotion.clean(new)
        if new:
            memory.apply_compress(new, len(old))
    except Exception as e:
        log.warning("compress failed: %s", e)


FACTS_PROMPT = """Ты модуль долговременной памяти ассистента. Из реплики пользователя выпиши НОВЫЕ устойчивые факты
о нём самом, которые стоит помнить месяцами: имя, возраст, город, учёба/работа, проекты, увлечения, любимое
и нелюбимое, близкие люди и питомцы (с именами), цели и планы с датами, здоровье, привычки.
НЕ записывай: разовые просьбы и команды, вопросы о мире, погоду, то, что уже есть в списке «Уже известно».
Каждый факт — короткое предложение в третьем лице («Его зовут Магомед», «Любит футбол», «Кота зовут Барсик»).
Если пользователь поправил старый факт — запиши исправленный. Если фактов нет — пустой список.
Верни ТОЛЬКО JSON: {{"facts": ["...", "..."]}}
Уже известно: {known}
Предыдущий ответ ассистента (для контекста): {prev}
Реплика пользователя: {text}"""

PERSONAL_RE = re.compile(r"\b(я|меня|мне|мой|моя|моё|мое|мои|моего|моей|моим|мы|наш|наша|у нас|зовут|"
                         r"люблю|нравится|ненавижу|живу|учусь|работаю|i|i'm|my|me|we|our)\b", re.I)


async def extract_facts(user_text: str, prev_reply: str = ""):
    """Фоново вытаскивает из реплики факты о собеседнике и кладёт их в долговременную память."""
    if len(user_text) < 8 or not PERSONAL_RE.search(user_text):
        return
    if not await ollama_alive() or not (model := await pick_model()):
        return
    known = "; ".join(memory.facts()[-40:]) or "ничего"
    prompt = FACTS_PROMPT.format(known=known, prev=prev_reply[:300], text=user_text[:800])
    payload = {"model": model, "stream": False, "format": "json", "keep_alive": keep_alive(),
               "messages": [{"role": "user", "content": prompt}], "options": {"temperature": 0, "num_ctx": 8192}}
    if model.startswith("qwen3"):
        payload["think"] = False
    try:
        async with httpx.AsyncClient(timeout=40) as c:
            r = await post_chat(c, payload)
            got = json.loads(r.json()["message"]["content"]).get("facts", [])
        for f in got[:5]:
            if isinstance(f, str) and 4 <= len(f) <= 200 and not CJK.search(f):
                if memory.remember(f, source="auto"):
                    log.info("remembered: %s", f)
    except Exception as e:
        log.warning("extract_facts failed: %s", e)


async def warmup():
    """«Будит» ядро: загружает модель в видеопамять заранее (облачному мозгу это не нужно)."""
    if claude.active():
        return True
    if not await ensure_ollama():
        return False
    model = await pick_model()
    if not model:
        return False
    try:
        async with httpx.AsyncClient(timeout=120) as c:
            await c.post(ollama_url() + "/api/generate", json={"model": model, "prompt": "", "keep_alive": keep_alive(), "options": {"num_ctx": 8192}})
        return True
    except Exception:
        return False
