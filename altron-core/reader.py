"""Чтение с экрана: «перескажи эту страницу / книгу / статью», «прочитай мне вслух», «читай дальше».

Откуда берётся текст (по порядку):
  1) выделенный текст в окне, где ты читаешь (как у «объясни этот код»);
  2) в браузере или PDF-читалке — весь текст страницы (Ctrl+A, Ctrl+C; буфер обмена потом возвращается как был).
     В редакторах и терминалах Ctrl+A не нажимаем — там это может испортить работу;
  3) иначе — снимок экрана, текст читает мозг со «зрением».
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

log = logging.getLogger("altron.reader")

READERS = {"msedge.exe", "chrome.exe", "firefox.exe", "opera.exe", "browser.exe", "brave.exe", "vivaldi.exe",
           "yandex.exe", "acrord32.exe", "acrobat.exe", "sumatrapdf.exe", "foxitpdfreader.exe", "foxitreader.exe",
           "pdfxedit.exe", "djvureader.exe", "calibre.exe", "ebook-viewer.exe", "thorium.exe"}

RETELL_RE = re.compile(r"(перескаж\w*|пересказ\w*|кратко\s+(расскажи|перескажи|изложи)|сделай\s+(краткое\s+)?(резюме|выжимку|конспект)|"
                       r"(о\s+ч[её]м|про\s+что)\s+(эта|этот|это|тут|здесь)\s*(страниц\w*|стать\w*|книг\w*|глав\w*|сайт\w*|текст\w*|видео)?|"
                       r"главн\w+\s+мысл\w*|tl;?dr|summar\w*)", re.I)
READ_RE = re.compile(r"(прочитай|прочти|почитай|зачитай|читай)\w*\s+(мне\s+)?(вслух\s+)?"
                     r"(эту\s+|этот\s+|это\s+|с\s+)?(страниц\w*|стать\w*|книг\w*|глав\w*|текст\w*|экран\w*|сайт\w*|вслух|что\s+(тут|здесь|на\s+экране))", re.I)
MORE_RE = re.compile(r"^\W*(ультрон\W+)?(читай|продолжай\s+читать|читай\s+дальше|дальше\s+читай|продолжи(\s+чтение)?|дальше)\W*$", re.I)
WHERE_RE = re.compile(r"(экран|страниц|стать|книг|глав|сайт|текст|тут|здесь|это|вслух|pdf|документ)", re.I)

_rest = {"text": "", "ts": 0.0}

RETELL_RULES = """ТЫ ПЕРЕСКАЗЫВАЕШЬ ТЕКСТ, который собеседник сейчас читает на экране (страница сайта, статья, книга, документ).
Перескажи по-русски, своими словами, живо и понятно — так, чтобы человек понял суть, не читая.
- Начни с одной фразы: что это за текст и о чём он.
- Потом главное: ключевые мысли / события / факты по порядку (для книги — сюжет: кто, что произошло, чем закончилось).
- В конце — одна фраза-вывод: что из этого важно.
Объём: 6–12 предложений, без markdown, без списков со звёздочками (ответ звучит голосом).
Не выдумывай того, чего нет в тексте. Меню сайта, рекламу, кнопки и куки-баннеры игнорируй.
Если собеседник спросил что-то конкретное про текст — ответь именно на это."""


def wants(text: str) -> str | None:
    """'retell' | 'read' | 'more' | None."""
    t = (text or "").strip()
    if MORE_RE.match(t) and _rest["text"] and time.time() - _rest["ts"] < 1800:
        return "more"
    if RETELL_RE.search(t) and (WHERE_RE.search(t) or len(t) < 40):
        return "retell"
    if READ_RE.search(t):
        return "read"
    return None


def _clean(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t ]+", " ", text)
    lines = [ln.strip() for ln in text.split("\n")]
    # короткие строчки меню/кнопок в начале страницы выбрасываем, оставляем абзацы
    out = [ln for ln in lines if ln and (len(ln) > 30 or re.search(r"[.!?:]$", ln))]
    text = "\n".join(out) if sum(map(len, out)) > 400 else "\n".join(ln for ln in lines if ln)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def grab_text() -> tuple[str, str]:
    """(текст, откуда). Синхронно — вызывать в потоке."""
    import codehelp
    hwnd, proc = codehelp.work_window()
    if not hwnd:
        return "", ""
    title = codehelp._title(hwnd)
    sel = codehelp.grab_selection(hwnd, proc)
    if sel and len(sel.strip()) > 80:
        return sel, f"выделенный текст ({title[:60]})"
    if proc not in READERS:
        return "", title
    import actions
    u32 = codehelp.u32
    old = codehelp.clipboard_text()
    seq = u32.GetClipboardSequenceNumber()
    got = ""
    try:
        if u32.GetForegroundWindow() != hwnd and not actions.focus(hwnd):
            return "", title
        actions.keys("ctrl", "a", pause=0.03)
        time.sleep(0.08)
        actions.keys("ctrl", "c", pause=0.03)
        deadline = time.time() + 1.2
        while time.time() < deadline and u32.GetClipboardSequenceNumber() == seq:
            time.sleep(0.04)
        if u32.GetClipboardSequenceNumber() != seq:
            got = codehelp.clipboard_text()
    finally:
        try:
            if u32.GetClipboardSequenceNumber() != seq and old:
                actions.set_clipboard(old)
        except Exception:
            pass
    return got, title


async def _brain(msgs: list, image: bool, max_tokens: int = 1400):
    import claude
    import llm
    if claude.active():
        yield {"brain": "cloud", "model": claude.model()}
        async for piece in claude.stream(msgs, think=False, max_tokens=max_tokens, effort="low"):
            yield piece
        return
    if not await llm.ensure_ollama():
        yield "Мозг сейчас недоступен — выбери облачный мозг в «Режиме Ультрона»."
        return
    model = await (llm.vision_model() if image else llm.pick_model())
    if not model:
        yield "Чтобы читать с экрана, нужна модель со зрением — или выбери облачный мозг."
        return
    yield {"brain": "vision" if image else "chat", "model": model}
    async for piece in llm.stream_ollama(msgs, model, num_ctx=16384, temperature=0.3, max_tokens=max_tokens):
        yield piece


def _chunk(text: str, size: int = 1800) -> tuple[str, str]:
    if len(text) <= size:
        return text, ""
    cut = max(text.rfind(". ", 0, size), text.rfind("\n", 0, size))
    cut = cut + 1 if cut > size // 2 else size
    return text[:cut].strip(), text[cut:].strip()


async def stream(user_text: str):
    """Генератор для чата: dict-события и куски ответа."""
    import persona
    import screen
    kind = wants(user_text) or "retell"
    if kind == "more":
        part, rest = _chunk(_rest["text"])
        _rest.update(text=rest, ts=time.time())
        yield {"brain": "command"}
        yield part + ("\n\nПродолжить — скажи «читай дальше»." if rest else "\n\nЭто всё.")
        return
    yield {"status": "Читаю, что у тебя на экране…"}
    try:
        text, where = await asyncio.to_thread(grab_text)
    except Exception as e:
        log.warning("reader grab failed: %s", e)
        text, where = "", ""
    text = _clean(text or "")
    image = None
    if len(text) < 200:
        try:
            image = screen.recent() or await asyncio.to_thread(screen.capture)
            screen.forget()
            text = ""
        except Exception as e:
            log.warning("reader screen failed: %s", e)
            yield {"brain": "none"}
            yield "Не получилось ни взять текст, ни снять экран."
            return
    if kind == "read" and text:
        part, rest = _chunk(text)
        _rest.update(text=rest, ts=time.time())
        yield {"brain": "command"}
        yield part + ("\n\nПродолжить — скажи «читай дальше»." if rest else "")
        return
    p = persona.current()
    if kind == "read":                     # читать вслух со снимка: мозг переписывает текст как есть
        rules = ("Перепиши ДОСЛОВНО основной текст со снимка экрана (статью, страницу книги), без меню и кнопок, "
                 "без комментариев и markdown. Если текста нет — коротко скажи, что видишь.")
    else:
        rules = RETELL_RULES
    sysmsg = p["character"] + "\n\n" + rules + f"\nТы — {p['name']}. Без эмодзи."
    if image:
        um = {"role": "user", "content": user_text + "\n\n[Текст — на приложенном снимке экрана.]", "images": [image]}
    else:
        body = text[:60000]
        cut = " (текст длинный — дана первая часть)" if len(text) > 60000 else ""
        um = {"role": "user", "content": f"{user_text}\n\nИсточник: {where or 'экран'}{cut}.\n\nТЕКСТ:\n{body}"}
    yield {"status": "Пересказываю…" if kind == "retell" else "Читаю…"}
    async for piece in _brain([{"role": "system", "content": sysmsg}, um], bool(image),
                              max_tokens=2500 if kind == "read" else 1400):
        yield piece
