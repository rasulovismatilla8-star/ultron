"""Маскот-помощник (Ctrl+Alt+V): маленький робот прилетает, смотрит на экран и подсказывает, что не так.

Снимок делает приложение (окна ассистента на время снимка прячутся), здесь — только разбор снимка мозгом:
облачный (если выбран и умеет картинки) или локальная модель со зрением.
"""
import logging
import re

log = logging.getLogger("altron.mascot")

RULES = """ТЫ — МАЛЕНЬКИЙ РОБОТ-ПОМОЩНИК. Пользователь нажал кнопку «найди проблему» — к сообщению приложен снимок его экрана.
Найди на снимке проблему: ошибку, красный текст, предупреждение, исключение в терминале, баг в коде,
сломанную вёрстку, зависшее окно, что-то подозрительное. Назови её и скажи, как исправить — конкретно.
Если проблем не видно — коротко скажи, что видишь, и дай один полезный совет по тому, что на экране.
Не выдумывай того, чего нет на снимке. Пароли, номера карт и коды не зачитывай.
Ответ звучит голосом: по-русски, 2–3 коротких предложения, без списков, markdown и эмодзи.
Первым словом поставь метку: [ПРОБЛЕМА] если нашёл проблему, иначе [ОК]."""

QUESTION = "Посмотри на мой экран: есть ли тут проблема или ошибка? Если есть — как исправить?"

WANT_RE = re.compile(r"(робот\w*|маскот\w*|помощник\w*).{0,25}(найди|посмотри|глянь|проверь|ищи)|"
                     r"найди\s+(мне\s+)?(проблем\w*|ошибк\w*)\s+на\s+экране|что\s+не\s+так\s+на\s+экране", re.I)


def wants(text: str) -> bool:
    return bool(WANT_RE.search(text or ""))


_TAG = re.compile(r"^\s*\[(ПРОБЛЕМА|ОК|OK)\]\s*", re.I)


def _parse(text: str) -> dict:
    text = (text or "").strip()
    m = _TAG.match(text)
    if m:
        problem = m.group(1).upper() == "ПРОБЛЕМА"
        text = text[m.end():].strip()
    else:
        problem = bool(re.search(r"ошибк|проблем|не работает|исключени|error|exception|failed", text, re.I))
    text = re.sub(r"[*_#`]+", "", text)
    return {"text": text or "Ничего не разглядел — попробуй ещё раз.", "problem": problem}


async def _cloud(img: str) -> str:
    import claude
    msgs = [{"role": "system", "content": RULES},
            {"role": "user", "content": QUESTION, "images": [img]}]
    out = []
    async for piece in claude.stream(msgs, think=False, max_tokens=700, effort="low"):
        if isinstance(piece, str):
            out.append(piece)
    return "".join(out)


async def _local(img: str) -> str:
    import llm
    if not await llm.ensure_ollama() or not (model := await llm.vision_model()):
        return ("[ОК] Чтобы видеть экран, нужна модель со зрением: выбери облачный мозг с картинками "
                "или поставь qwen3-vl.")
    msgs = [{"role": "system", "content": RULES},
            {"role": "user", "content": QUESTION, "images": [img]}]
    out = []
    async for piece in llm.stream_ollama(msgs, model, num_ctx=8192, temperature=0.3, max_tokens=350):
        if isinstance(piece, str):
            out.append(piece)
    return "".join(out)


async def look(img: str) -> dict:
    """Разбор снимка: {"text", "problem", "brain"}."""
    import claude
    if claude.active():
        try:
            text = await _cloud(img)
            if text.strip():
                return {**_parse(text), "brain": "cloud"}
        except Exception as e:                       # модель без «зрения», лимит — пробуем локальную
            log.warning("mascot cloud vision failed: %s", e)
    try:
        return {**_parse(await _local(img)), "brain": "local"}
    except Exception as e:
        log.warning("mascot local vision failed: %s", e)
        return {"text": "Не получилось разобрать экран: мозг сейчас недоступен.", "problem": False, "brain": "none"}
