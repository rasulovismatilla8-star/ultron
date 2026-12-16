"""«Режим Ультрона» — выбор мозга.

Claude (Haiku / Sonnet / Opus) идёт по прямому ключу Anthropic — со своим поиском в интернете и размышлениями.
Остальные модели — бесплатные, в облаке (память ПК не тратится):
  OpenRouter       — все бесплатные модели (:free) и автороутер openrouter/free (общий лимит ~50 запросов в день);
  Groq             — бесплатный лимит без карты, очень быстрые ответы (ключ: console.groq.com/keys);
  Google AI Studio — Gemini, бесплатный лимит без карты (ключ: aistudio.google.com/apikey).
Все они говорят на «языке OpenAI» (chat/completions) — здесь один общий клиент для них: поток текста,
вызов инструментов (агент, задачи на ПК) и картинки (снимок экрана), в том же формате, что и Claude-модуль.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid

import httpx

import config

log = logging.getLogger("altron.brains")

PROVIDERS = {
    "anthropic": {"name": "Claude", "key": "ANTHROPIC_API_KEY", "setting": "CLAUDE_MODEL",
                  "keys_url": "https://console.anthropic.com/settings/keys", "paid": True,
                  "note": "Прямой ключ Anthropic: поиск в интернете, зрение, размышления. Платно по токенам."},
    "openrouter": {"name": "OpenRouter · бесплатные", "key": "OPENROUTER_API_KEY", "setting": "OPENROUTER_BRAIN_MODEL",
                   "base": "https://openrouter.ai/api/v1", "keys_url": "https://openrouter.ai/settings/keys",
                   "note": "~50 бесплатных запросов в день на все модели вместе (и на Agent Room)."},
    "groq": {"name": "Groq · бесплатно", "key": "GROQ_API_KEY", "setting": "GROQ_BRAIN_MODEL",
             "base": "https://api.groq.com/openai/v1", "keys_url": "https://console.groq.com/keys",
             "note": "Бесплатный лимит без карты, самые быстрые ответы. Ключ — за минуту на console.groq.com."},
    "gemini": {"name": "Google AI Studio · бесплатно", "key": "GEMINI_API_KEY", "setting": "GEMINI_BRAIN_MODEL",
               "base": "https://generativelanguage.googleapis.com/v1beta/openai",
               "keys_url": "https://aistudio.google.com/apikey",
               "note": "Gemini с бесплатным лимитом без карты. Ключ — на aistudio.google.com."},
}

CLAUDE_MODELS = [
    {"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "note": "быстрый и лёгкий"},
    {"id": "claude-sonnet-5-5", "name": "Claude Sonnet 5.5", "note": "баланс скорости и ума"},
    {"id": "claude-opus-5-5", "name": "Claude Opus 5.5", "note": "самый умный"},
]

# не модели для разговора (музыка, речь, эмбеддинги, фильтры)
NOT_CHAT = re.compile(r"lyria|whisper|tts|embed|guard|imagen|image|veo|aqa|playai|orpheus|distil|"
                      r"native-audio|live|learnlm|robotics|computer-use|toolcall", re.I)


def has_key(prov: str) -> bool:
    p = PROVIDERS.get(prov)
    return bool(p and (config.get(p["key"]) or "").strip())


# ---------------------------------------------------------------- каталог

_cache: dict = {}


async def _list(prov: str) -> list[dict]:
    """Модели провайдера (кеш на час). OpenRouter — публичный список, остальным нужен ключ."""
    c = _cache.get(prov)
    if c and time.time() - c[0] < 3600:
        return c[1]
    p = PROVIDERS[prov]
    items: list[dict] = []
    async with httpx.AsyncClient(timeout=20) as cl:
        if prov == "openrouter":
            r = await cl.get(p["base"] + "/models")
            r.raise_for_status()
            for m in r.json().get("data", []):
                pr = m.get("pricing") or {}
                free = m["id"].endswith(":free") or m["id"] == "openrouter/free"
                if not free or NOT_CHAT.search(m["id"]) or str(pr.get("prompt", "0")) not in ("0", "0.0"):
                    continue
                name = re.sub(r"\s*\(free\)\s*$", "", m.get("name") or m["id"], flags=re.I)
                items.append({"id": m["id"], "name": name, "ctx": m.get("context_length") or 0,
                              "note": "сам выбирает свободную модель" if m["id"] == "openrouter/free" else ""})
        else:
            if not has_key(prov):
                return []
            r = await cl.get(p["base"] + "/models", headers={"Authorization": f"Bearer {config.get(p['key']).strip()}"})
            r.raise_for_status()
            for m in r.json().get("data", []):
                mid = str(m.get("id") or "").removeprefix("models/")
                if not mid or NOT_CHAT.search(mid) or (prov == "gemini" and not mid.startswith(("gemini", "gemma"))):
                    continue
                items.append({"id": mid, "name": _pretty(mid), "ctx": m.get("context_window") or 0, "note": ""})
    items.sort(key=lambda x: (x["id"] != "openrouter/free", -(x["ctx"] or 0), x["name"]))
    _cache[prov] = (time.time(), items)
    return items


def _pretty(mid: str) -> str:
    s = mid.split("/")[-1].replace("-", " ")
    return re.sub(r"\b([a-z])", lambda m: m.group(1).upper(), s)


def current() -> dict:
    import claude
    prov = claude.provider()
    return {"provider": prov, "model": claude.model(), "cloud": claude.active(),
            "name": PROVIDERS.get(prov, {}).get("name", prov)}


async def catalog() -> dict:
    groups = [{"provider": "anthropic", **_pub("anthropic"), "models": CLAUDE_MODELS}]
    lists = await asyncio.gather(*[_list(p) for p in ("openrouter", "groq", "gemini")], return_exceptions=True)
    for prov, items in zip(("openrouter", "groq", "gemini"), lists):
        err = ""
        if isinstance(items, Exception):
            err = "не удалось получить список: " + str(items)[:100]
            items = []
        groups.append({"provider": prov, **_pub(prov), "models": items, "error": err})
    return {"current": current(), "groups": groups,
            "free_count": sum(len(g["models"]) for g in groups if not g.get("paid"))}


def _pub(prov: str) -> dict:
    p = PROVIDERS[prov]
    return {"name": p["name"], "note": p["note"], "keys_url": p["keys_url"], "has_key": has_key(prov),
            "paid": bool(p.get("paid")), "key_name": p["key"]}


def select(prov: str, model: str) -> dict:
    """Переключить мозг. Облачный мозг включается («всегда облако»), клиент пересоздаётся при следующем запросе."""
    if prov not in PROVIDERS:
        raise ValueError("неизвестный провайдер")
    model = (model or "").strip()
    if not model:
        raise ValueError("не выбрана модель")
    vals = {"BRAIN_PROVIDER": prov, PROVIDERS[prov]["setting"]: model, "CLAUDE_MODE": "always"}
    config.update(vals)
    log.info("brain switched: %s / %s", prov, model)
    return current()


# ---------------------------------------------------------------- голосом: «переключись на сонет»

SWITCH_RE = re.compile(r"(переключ\w*|смени\w*|поменяй|постав\w*|включи|используй|давай)\s+(.{0,40}?)"
                       r"(мозг\w*|модел\w*|нейросет\w*|режим\w*\s+ультрон\w*)?\s*(на\s+)?(?P<name>[\w .\-]{3,40})$", re.I)
ALIASES = {
    "хайку": "claude-haiku-5-5", "haiku": "claude-haiku-5-5", "хаику": "claude-haiku-5-5",
    "сонет": "claude-sonnet-5-5", "соннет": "claude-sonnet-5-5", "sonnet": "claude-sonnet-5-5",
    "опус": "claude-opus-5-5", "opus": "claude-opus-5-5",
}
FREE_ALIASES = {"гемма": "gemma", "джемма": "gemma", "немотрон": "nemotron", "нематрон": "nemotron",
                "мьюз": "muse", "муза": "muse", "эмбер": "ember", "флинт": "flint", "лама": "llama", "ллама": "llama",
                "квен": "qwen", "дипсик": "deepseek", "джемини": "gemini", "гемини": "gemini", "мистраль": "mistral",
                "кими": "kimi", "гпт": "gpt", "лфм": "lfm", "бесплатн": "openrouter/free"}


def wants_switch(text: str) -> bool:
    t = (text or "").lower()
    if not re.search(r"мозг|модел|нейросет|режим\w* ультрон", t):
        return bool(re.search(r"(переключ\w*|смени\w*)\s+(ся\s+)?на\s+(клод\w*\s+)?(хайку|хаику|сонет|соннет|опус|haiku|sonnet|opus)\b", t))
    return bool(re.search(r"переключ|смени|поменяй|постав|используй", t))


async def voice_switch(text: str) -> str:
    """Ответ Ультрона на «переключи мозг на …» (с эмоцией в квадратных скобках)."""
    t = (text or "").lower()
    for alias, mid in ALIASES.items():
        if re.search(rf"\b{alias}", t):
            if not has_key("anthropic"):
                return "[concern] Для Claude нужен ключ Anthropic — добавь его в настройках."
            select("anthropic", mid)
            return f"[proud] Готово: теперь думаю на {_say(next(m['name'] for m in CLAUDE_MODELS if m['id'] == mid))}."
    want = None
    for ru, lat in FREE_ALIASES.items():
        if ru in t:
            want = lat
            break
    if not want:
        m = re.search(r"\bна\s+([a-z][\w.\-]+)", t)
        want = m.group(1) if m else None
    if not want:
        return "[curious] На какую модель переключиться? Скажи, например: «на Sonnet» или «на Гемму»."
    for prov in ("openrouter", "groq", "gemini"):
        if prov != "openrouter" and not has_key(prov):
            continue
        try:
            items = await _list(prov)
        except Exception:
            continue
        hit = next((m for m in items if want == m["id"] or want in m["id"].lower()), None)
        if hit:
            if not has_key(prov):
                return f"[concern] Для этой модели нужен ключ {PROVIDERS[prov]['name']} — добавьте его в настройках."
            select(prov, hit["id"])
            return f"[proud] Переключился на {_say(hit['name'])}. Это бесплатная модель — отвечать буду через неё."
    return "[concern] Такой бесплатной модели не нашёл. Полный список — в «Режиме Ультрона» на главной панели."


def _say(name: str) -> str:
    return re.sub(r"\s*\((free|бесплатно)\)", "", name).replace(":free", "")


# ---------------------------------------------------------------- клиент «языка OpenAI»

class BrainError(RuntimeError):
    pass


def _headers(prov: str) -> dict:
    h = {"Authorization": f"Bearer {(config.get(PROVIDERS[prov]['key']) or '').strip()}"}
    if prov == "openrouter":
        h["X-Title"] = "ULTRON"
    return h


def _txt(content) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False) if content is not None else ""


def to_openai(messages: list, json_mode: bool = False) -> list:
    """Сообщения Ультрона (формат Ollama) → chat/completions: один system в начале, tool_call_id у результатов."""
    system, out, pending = [], [], []

    def push(msg):
        if out and out[-1]["role"] == msg["role"] == "user" and isinstance(out[-1]["content"], str) \
                and isinstance(msg["content"], str):
            out[-1]["content"] += "\n\n" + msg["content"]
        else:
            out.append(msg)

    def close():
        while pending:
            out.append({"role": "tool", "tool_call_id": pending.pop(0), "content": "(нет результата)"})

    for m in messages:
        role = m.get("role")
        text = _txt(m.get("content"))
        if role == "system":
            if not out:
                system.append(text)
            else:
                close()
                push({"role": "user", "content": "[Указание системы] " + text})
        elif role == "user":
            close()
            imgs = m.get("images") or []
            if imgs:
                push({"role": "user", "content": [{"type": "text", "text": text}] + [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + i}} for i in imgs]})
            else:
                push({"role": "user", "content": text or "…"})
        elif role == "assistant":
            close()
            calls = []
            for c in m.get("tool_calls") or []:
                fn = c.get("function", {})
                args = fn.get("arguments") or {}
                cid = c.get("id") or "call_" + uuid.uuid4().hex[:16]
                calls.append({"id": cid, "type": "function", "function": {
                    "name": fn.get("name", ""), "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}})
            msg = {"role": "assistant", "content": text or ("" if calls else "…")}
            if calls:
                msg["tool_calls"] = calls
                pending[:] = [c["id"] for c in calls]
            out.append(msg)
        elif role == "tool":
            if pending:
                out.append({"role": "tool", "tool_call_id": pending.pop(0), "content": text or "(пусто)"})
                if m.get("images"):        # картинку в результат инструмента кладём отдельным сообщением
                    close()
                    push({"role": "user", "content": [{"type": "text", "text": "Снимок к результату:"}] + [
                        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + i}} for i in m["images"]]})
            else:
                push({"role": "user", "content": "[Результат] " + text})
    close()
    if json_mode:
        system.append("Ответь ТОЛЬКО одним JSON-объектом — без пояснений, без markdown и без ```.")
    sys_text = "\n\n".join(s for s in system if s.strip())
    return ([{"role": "system", "content": sys_text}] if sys_text else []) + (out or [{"role": "user", "content": "…"}])


def _tools(tools) -> list:
    out = []
    for t in tools or []:
        f = t.get("function", t)
        out.append({"type": "function", "function": {"name": f["name"], "description": f.get("description", ""),
                                                     "parameters": f.get("parameters") or {"type": "object", "properties": {}}}})
    return out


def _limit(prov: str, n: int) -> int:
    return min(n, 8000) if prov in ("groq", "gemini") else n


def _error(prov: str, model: str, status: int, text: str) -> BrainError:
    name = PROVIDERS[prov]["name"].split(" ·")[0]
    low = text.lower()
    if status == 401 or status == 403:
        return BrainError(f"ключ {name} не принят — проверьте его в настройках")
    if status == 429 and ("per-day" in low or "per day" in low or "daily" in low or "quota" in low):
        return BrainError(f"закончился дневной бесплатный лимит {name} — выберите другую модель в «Режиме Ультрона»")
    if status == 429:
        return BrainError(f"429 модель {_say(model)} сейчас перегружена")
    if status == 404:
        return BrainError(f"модель {model} больше недоступна у {name} — выберите другую")
    return BrainError(f"{name} {status}: {text[:160]}")


def _retriable(e: Exception) -> bool:
    s = str(e)
    return s.startswith("429 ") or bool(re.search(r"\b5\d\d\b", s)) or isinstance(e, httpx.HTTPError)


def chain(prov: str, model: str) -> list[str]:
    """Основная модель и запасная: у OpenRouter — автороутер по свободным бесплатным моделям."""
    if prov == "openrouter" and model != "openrouter/free":
        return [model, "openrouter/free"]
    return [model]


class _ThinkFilter:
    """Убирает из потока рассуждения моделей вида <think>…</think> (их не надо ни показывать, ни озвучивать)."""

    def __init__(self):
        self.buf, self.inside = "", False

    def feed(self, t: str) -> str:
        self.buf += t
        out = ""
        while self.buf:
            if self.inside:
                i = self.buf.find("</think>")
                if i < 0:
                    self.buf = self.buf[-8:]
                    return out
                self.buf, self.inside = self.buf[i + 8:], False
            else:
                i = self.buf.find("<think>")
                if i < 0:
                    keep = 0
                    for k in range(1, 7):                    # «<thi» может прийти разорванным
                        if self.buf.endswith("<think>"[:k]):
                            keep = k
                    out, self.buf = out + self.buf[:len(self.buf) - keep], self.buf[len(self.buf) - keep:]
                    return out
                out, self.buf, self.inside = out + self.buf[:i], self.buf[i + 7:], True
        return out


async def once(prov: str, model: str, payload: dict) -> dict:
    """Один ответ целиком (с инструментами, если они переданы) → сообщение в формате Ultron/Ollama."""
    opts = payload.get("options") or {}
    tools = _tools(payload.get("tools"))
    max_tokens = max(int(opts.get("num_predict") or 0), 16000 if tools else 0) or 8000
    msgs = to_openai(payload.get("messages") or [], payload.get("format") == "json")
    err = None
    for m in chain(prov, model):
        body = {"model": m, "messages": msgs, "max_tokens": _limit(prov, max_tokens)}
        if tools:
            body["tools"] = tools
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20)) as c:
                r = await c.post(PROVIDERS[prov]["base"] + "/chat/completions", json=body, headers=_headers(prov))
            if r.status_code >= 400:
                raise _error(prov, m, r.status_code, r.text)
            d = r.json()
            if d.get("error"):
                raise BrainError(str(d["error"])[:200])
            msg = (d.get("choices") or [{}])[0].get("message") or {}
            text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()
            calls = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                calls.append({"id": tc.get("id") or "call_" + uuid.uuid4().hex[:16],
                              "function": {"name": fn.get("name", ""), "arguments": args if isinstance(args, dict) else {}}})
            if payload.get("format") == "json":
                j = re.search(r"\{.*\}", text, re.S)
                text = j.group(0) if j else "{}"
            return {"role": "assistant", "content": text, "tool_calls": calls}
        except Exception as e:
            err = e
            if not _retriable(e):
                break
            log.warning("brain %s/%s failed (%s), trying next", prov, m, str(e)[:120])
    raise err if isinstance(err, BrainError) else BrainError(str(err)[:200])


async def stream(prov: str, model: str, messages: list, max_tokens: int = 8000):
    """Поток текста ответа. Если модель занята — запасная; если не вышло вовсе — понятная фраза вместо тишины."""
    msgs = to_openai(messages)
    err = None
    for m in chain(prov, model):
        got = False
        flt = _ThinkFilter()
        body = {"model": m, "messages": msgs, "max_tokens": _limit(prov, max_tokens), "stream": True}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20)) as c:
                async with c.stream("POST", PROVIDERS[prov]["base"] + "/chat/completions", json=body,
                                    headers=_headers(prov)) as r:
                    if r.status_code >= 400:
                        raise _error(prov, m, r.status_code, (await r.aread()).decode("utf-8", "replace"))
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            d = json.loads(data)
                        except Exception:
                            continue
                        if d.get("error"):
                            raise BrainError(str(d["error"].get("message") if isinstance(d["error"], dict) else d["error"])[:200])
                        ch = d.get("choices") or []
                        t = ((ch[0].get("delta") or {}).get("content") if ch else "") or ""
                        t = flt.feed(t)
                        if t:
                            got = True
                            yield t
            if got:
                return
            err = BrainError(f"модель {_say(m)} ответила пустотой")
        except Exception as e:
            if got:                        # оборвалось на середине — оставляем сказанное
                log.warning("brain stream cut: %s", e)
                return
            err = e
            if not _retriable(e) and not isinstance(e, BrainError):
                break
            if isinstance(e, BrainError) and not _retriable(e):
                break
            log.warning("brain %s/%s failed (%s), trying next", prov, m, str(e)[:120])
    yield f"Мой мозг сейчас не отвечает: {str(err)[:160]}. Можно переключить модель в «Режиме Ультрона»."
