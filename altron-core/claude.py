"""Мозг Ультрона в облаке — Claude API (Anthropic).

Включается, когда задан ключ (хранится зашифрованным, см. config.SECRET_KEYS) и режим CLAUDE_MODE = "always".
Тогда ВСЕ обращения к модели — разговор, код, поиск, зрение по снимку экрана, многошаговые задачи, агент,
память — идут в Claude, а локальная Ollama не нужна.

Остальной код Ультрона писался под формат Ollama (сообщения с "tool_calls", роль "tool"), поэтому здесь —
переводчик в формат Anthropic и обратно. Блоки ответа Claude (включая блоки размышлений) сохраняются в
сообщении как "_claude" и при следующем запросе отправляются обратно без изменений — так требует API.
"""
import base64
import json
import logging
import re
import uuid

import config

log = logging.getLogger("altron.claude")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_state = {"client": None, "key": None, "fallbacks": True}


OPENROUTER_BASE = "https://openrouter.ai/api"   # вход OpenRouter, совместимый с Anthropic Messages API


def provider() -> str:
    """Через кого идёт мозг: anthropic (прямой ключ Claude), openrouter, groq или gemini («Режим Ультрона»).
    Если у выбранного провайдера нет ключа — первый, у которого ключ есть (сначала Anthropic, потом OpenRouter)."""
    import brains
    p = (config.get("BRAIN_PROVIDER") or "anthropic").strip().lower()
    if p not in brains.PROVIDERS:
        p = "anthropic"
    if brains.has_key(p):
        return p
    for alt in ("anthropic", "openrouter", "groq", "gemini"):
        if brains.has_key(alt):
            return alt
    return p


def key() -> str:
    import brains
    return (config.get(brains.PROVIDERS[provider()]["key"]) or "").strip()


def model() -> str:
    import brains
    prov = provider()
    m = (config.get("CLAUDE_MODEL") or "claude-opus-5-5").strip()
    if prov == "openrouter":
        m = (config.get("OPENROUTER_BRAIN_MODEL") or "").strip() or "openrouter/free"
        if "/" not in m:                                   # claude-sonnet-5-5 → anthropic/claude-sonnet-5.5
            m = "anthropic/" + re.sub(r"-(\d+)-(\d+)$", lambda x: f"-{x.group(1)}.{x.group(2)}", m)
    elif prov in ("groq", "gemini"):
        m = (config.get(brains.PROVIDERS[prov]["setting"]) or "").strip() or \
            {"groq": "openai/gpt-oss-120b", "gemini": "gemini-2.5-flash"}[prov]
    return m


def backend() -> str:
    """anthropic — запросы в формате Anthropic (Claude напрямую или Claude через OpenRouter);
    oai — бесплатные модели через «язык OpenAI» (brains.py)."""
    prov = provider()
    if prov == "anthropic" or (prov == "openrouter" and model().startswith("anthropic/")):
        return "anthropic"
    return "oai"


def native_web() -> bool:
    """Свой поиск в интернете посреди ответа есть только у Claude по прямому ключу.
    Остальным моделям свежие данные подкладывает поиск самого Ультрона."""
    return active() and provider() == "anthropic" and _state.get("web", True)


def active() -> bool:
    """Облачный мозг включён: есть ключ и режим «всегда Claude»."""
    return bool(key()) and (config.get("CLAUDE_MODE") or "").lower() == "always"


def client():
    from anthropic import AsyncAnthropic
    k = key()
    prov = provider()
    if _state["client"] is None or _state["key"] != (prov, k):
        if prov == "openrouter":
            # ключ OpenRouter уходит как Authorization: Bearer (так требует OpenRouter); модели — на его серверах
            _state["client"] = AsyncAnthropic(base_url=OPENROUTER_BASE, auth_token=k, max_retries=2, timeout=600,
                                              default_headers={"X-Title": "ULTRON"})
            _state["fallbacks"] = False                    # серверные запасные модели — функция Anthropic
            _state["plain"] = False
        else:
            _state["client"] = AsyncAnthropic(api_key=k, max_retries=2, timeout=600)
        _state["key"] = (prov, k)
    return _state["client"]


# ---------------------------------------------------------------- перевод форматов

def _tools(ollama_tools) -> list:
    out = []
    for t in ollama_tools or []:
        f = t.get("function", t)
        out.append({"name": f["name"], "description": f.get("description", ""),
                    "input_schema": f.get("parameters") or {"type": "object", "properties": {}}})
    return out


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False) if content is not None else ""


def convert(messages: list) -> tuple[str, list]:
    """Сообщения в стиле Ollama → (system, messages) для Claude.
    - начальные system-сообщения → общий system; system посреди разговора → текст от пользователя «[Указание]»;
    - assistant с tool_calls → блоки tool_use (или сохранённые блоки "_claude" как есть);
    - role "tool" → tool_result к очередному незакрытому tool_use;
    - соседние сообщения одной роли склеиваются (API этого требует)."""
    system, out, pending = [], [], []

    def add(role, blocks):
        blocks = [b for b in blocks if not (b.get("type") == "text" and not b.get("text", "").strip())]
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    def close_pending():
        while pending:
            add("user", [{"type": "tool_result", "tool_use_id": pending.pop(0), "content": "(нет результата)"}])

    for m in messages:
        role = m.get("role")
        if role == "system":
            if not out:
                system.append(_text(m.get("content")))
            else:
                close_pending()
                add("user", [{"type": "text", "text": "[Указание системы] " + _text(m.get("content"))}])
        elif role == "user":
            close_pending()
            blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}}
                      for img in m.get("images") or []]
            add("user", blocks + [{"type": "text", "text": _text(m.get("content"))}])
        elif role == "assistant":
            close_pending()
            if m.get("_claude"):
                blocks = [dict(b) for b in m["_claude"]]
            else:
                blocks = [{"type": "text", "text": _text(m.get("content"))}]
                for call in m.get("tool_calls") or []:
                    fn = call.get("function", {})
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    blocks.append({"type": "tool_use", "id": call.get("id") or "toolu_" + uuid.uuid4().hex[:20],
                                   "name": fn.get("name", ""), "input": args})
            add("assistant", blocks)
            pending[:] = [b["id"] for b in blocks if b.get("type") == "tool_use"]
        elif role == "tool":
            if pending:
                content = _text(m.get("content"))
                if m.get("images"):          # инструмент «посмотреть на экран» возвращает снимок — Claude его видит
                    content = [{"type": "text", "text": content}] + [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}}
                        for img in m["images"]]
                add("user", [{"type": "tool_result", "tool_use_id": pending.pop(0), "content": content}])
            else:
                add("user", [{"type": "text", "text": "[Результат] " + _text(m.get("content"))}])
    close_pending()
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(начало разговора)"}]})
    return "\n\n".join(s for s in system if s.strip()), out


# ---------------------------------------------------------------- запросы

def _effort(payload: dict) -> str:
    """Глубина размышлений: обычный разговор — low (быстро), JSON-подсказки — low,
    инструменты и задачи — medium, «подумай»/код — high."""
    if payload.get("think"):
        return "high"
    if payload.get("tools"):
        return "medium"
    return "low"


def _request(payload: dict) -> dict:
    system, msgs = convert(payload.get("messages") or [])
    if payload.get("format") == "json":
        system = (system + "\n\n" if system else "") + ("Ответь ТОЛЬКО одним JSON-объектом — без пояснений, "
                                                        "без markdown и без ```.")
    opts = payload.get("options") or {}
    tools = _tools(payload.get("tools"))
    # агенту и задачам — с запасом (целые файлы кода), обычному ответу — 8000
    max_tokens = max(int(opts.get("num_predict") or 0), 32000 if tools else 0) or 8000
    kw = {"model": model(), "max_tokens": max(1024, max_tokens), "messages": msgs,
          "output_config": {"effort": payload.get("effort") or _effort(payload)},
          "cache_control": {"type": "ephemeral"}}           # системный промпт одинаковый — кешируется, дешевле
    if system:
        kw["system"] = system
    if tools:
        kw["tools"] = tools
    # Sonnet 5.5: в простом разговоре — без размышлений (первые слова быстрее); задачи и «подумай» — с ними
    if model().startswith("claude-sonnet-5-5") and kw["output_config"]["effort"] == "low" and not tools:
        kw["thinking"] = {"type": "between_tools"}
    return kw


def _plain(kw: dict) -> dict:
    """Запрос без новых полей Anthropic — если посредник (OpenRouter) их не принимает."""
    return {k: v for k, v in kw.items() if k not in ("output_config", "cache_control", "thinking")}


def _compat_retry(e) -> bool:
    """OpenRouter отклонил незнакомое поле → дальше шлём упрощённые запросы."""
    if provider() == "openrouter" and not _state.get("plain") and "web_search" not in str(e):
        log.warning("openrouter rejected request, retrying plain: %s", str(e)[:200])
        _state["plain"] = True
        return True
    return False


def _stream_ctx(kw: dict):
    if _state.get("plain"):
        kw = _plain(kw)
    # с between_tools запасную модель на сервере не подключаем: её принимает только Sonnet 5.5
    if _state["fallbacks"] and "thinking" not in kw:
        # при отказе модели по соображениям безопасности сервер сам продолжит на подходящей запасной модели
        return client().beta.messages.stream(**kw, betas=[FALLBACK_BETA], fallbacks="default")
    return client().messages.stream(**kw)


async def _with_fallback_retry(fn):
    from anthropic import BadRequestError
    try:
        return await fn()
    except BadRequestError as e:
        if _state["fallbacks"] and "fallback" in str(e).lower():
            log.warning("server-side fallbacks unavailable, retrying without: %s", e)
            _state["fallbacks"] = False
            return await fn()
        if _compat_retry(e):
            return await fn()
        raise


def _json_only(text: str) -> str:
    m = re.search(r"\{.*\}", text or "", re.S)
    return m.group(0) if m else (text or "{}")


async def once(payload: dict) -> dict:
    """Один ответ целиком → сообщение в формате Ollama: {"role", "content", "tool_calls", "_claude"}."""
    if backend() == "oai":
        import brains
        return await brains.once(provider(), model(), payload)
    kw = _request(payload)

    async def run():
        async with _stream_ctx(kw) as s:
            return await s.get_final_message()

    msg = await _with_fallback_retry(run)
    text = "".join(b.text for b in msg.content if b.type == "text")
    if msg.stop_reason == "refusal":
        text = text or "Здесь я помочь не могу."
    calls = [{"id": b.id, "function": {"name": b.name, "arguments": dict(b.input or {})}}
             for b in msg.content if b.type == "tool_use"]
    if payload.get("format") == "json":
        text = _json_only(text)
    return {"role": "assistant", "content": text, "tool_calls": calls,
            "_claude": [b.model_dump(mode="json", exclude_none=True) for b in msg.content
                        if b.type in ("text", "tool_use", "thinking", "redacted_thinking")]}


def web_tools() -> list:
    """Встроенный поиск Claude: сам решает, когда искать (новости, курсы, погода, факты), и ищет на серверах
    Anthropic — без нашего кода. Город — чтобы «что нового» и «где поесть» были про твой город."""
    city = (config.get("HOME_CITY") or "").strip()
    t = {"type": "web_search_20260318", "name": "web_search", "max_uses": 4}
    if city:
        t["user_location"] = {"type": "approximate", "city": city, **({"timezone": config.get("TIMEZONE")} if config.get("TIMEZONE") else {})}
    return [t]


async def stream(messages: list, think: bool = False, max_tokens: int | None = None, effort: str | None = None,
                 web: bool = False):
    """Поток текста ответа (для разговора: первые слова появляются и озвучиваются сразу).
    web=True — Claude может сам заглянуть в интернет посреди ответа (наружу идёт только текст, без ссылок)."""
    if backend() == "oai":
        import brains
        async for t in brains.stream(provider(), model(), messages, max_tokens=max_tokens or 8000):
            yield t
        return
    kw = _request({"messages": messages, "think": think, "effort": effort,
                   "options": {"num_predict": max_tokens or 8000}})
    if web and native_web():
        kw["tools"] = (kw.get("tools") or []) + web_tools()
        # с between_tools заметки Claude между поисками («сначала найду…») приходят обычным текстом и
        # звучали бы вслух; в обычном (адаптивном) режиме они уходят в скрытые блоки размышлений
        kw.pop("thinking", None)
    from anthropic import BadRequestError
    try:
        for _round in range(4):
            async with _stream_ctx(kw) as s:
                async for t in s.text_stream:
                    yield t
                final = await s.get_final_message()
            if final.stop_reason != "pause_turn":
                break
            # долгий поиск: сервер поставил ответ на паузу — продолжаем с того же места
            kw["messages"] = kw["messages"] + [{"role": "assistant", "content": [
                b.model_dump(mode="json", exclude_none=True) for b in final.content]}]
    except BadRequestError as e:
        if _state["fallbacks"] and "fallback" in str(e).lower():
            _state["fallbacks"] = False
            async for t in stream(messages, think, max_tokens, effort, web):
                yield t
            return
        if web and "web_search" in str(e) and provider() == "anthropic":
            log.warning("web search unavailable, answering without it: %s", e)
            _state["web"] = False          # поиск выключен в организации — дальше отвечаем без него
            async for t in stream(messages, think, max_tokens, effort, False):
                yield t
            return
        if _compat_retry(e):
            async for t in stream(messages, think, max_tokens, effort, web):
                yield t
            return
        raise
    if final.stop_reason == "refusal" and not any(b.type == "text" and b.text for b in final.content):
        yield "Здесь я помочь не могу."


async def check() -> tuple[bool, str]:
    """Проверка ключа: короткий запрос. (ok, текст для человека)."""
    import anthropic
    if not key():
        return False, "ключ не задан"
    if backend() == "oai":
        try:
            r = await once({"messages": [{"role": "user", "content": "Ответь одним словом: работает?"}],
                            "options": {"num_predict": 400}})
            return True, f"{model()} отвечает: {r['content'][:60]}"
        except Exception as e:
            return False, str(e)[:200]
    try:
        r = await once({"messages": [{"role": "user", "content": "Ответь одним словом: работает?"}],
                        "options": {"num_predict": 1024}})
        return True, f"{model()} отвечает: {r['content'][:60]}"
    except anthropic.AuthenticationError:
        return False, "ключ неверный (" + ("OpenRouter" if provider() == "openrouter" else "Anthropic") + " не принял его)"
    except anthropic.PermissionDeniedError:
        return False, "у ключа нет доступа к этой модели"
    except anthropic.RateLimitError:
        return False, "превышен лимит запросов или закончился баланс"
    except anthropic.APIConnectionError:
        return False, f"нет связи с серверами {provider()} (интернет?)"
    except anthropic.APIStatusError as e:
        return False, f"ошибка API {e.status_code}: {str(e)[:120]}"
