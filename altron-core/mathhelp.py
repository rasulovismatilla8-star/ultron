"""Помощник по математике: разговорный репетитор + точная проверка ответа (SymPy).

«Реши уравнение 2x+3=11», «найди производную x^3·sin x», «посчитай интеграл от x^2 от 0 до 3»,
«объясни теорему Пифагора», «реши задачу на экране» (снимок), «включи помощника по математике» —
режим, в котором Ультрон ведёт тебя по шагам и спрашивает, понял ли ты, пока не скажешь «хватит математики».
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

log = logging.getLogger("altron.math")

_mode = {"on": False, "ts": 0.0}
MODE_TTL = 40 * 60

ON_RE = re.compile(r"(включи|запусти|давай|открой)\w*\s+(режим\w*\s+)?(помощник\w*\s+по\s+математик\w*|математик\w*|"
                   r"репетитор\w*\s+по\s+математик\w*)|помоги\s+(мне\s+)?с\s+(математик\w*|алгебр\w*|геометри\w*|домашк\w*\s+по\s+математик\w*)|"
                   r"^\W*(помощник|репетитор)\s+по\s+математик\w*\W*$", re.I)
OFF_RE = re.compile(r"(хватит|выключи|выйди\s+из|закончим|стоп)\w*\s+(с\s+)?(режим\w*\s+)?(математик\w*|репетитор\w*)", re.I)
TASK_RE = re.compile(
    r"(реши|решить|решите|вычисли|посчитай|найди|упрости|разложи|докажи|сократи)\w*\s+.*?"
    r"(уравнени|неравенств|систем|задач|пример|производн|интеграл|предел|корн|икс|\bx\b|дроб|выражени|логарифм|"
    r"синус|косинус|тангенс|площад|периметр|объ[её]м|процент|вероятност|матриц|определител|\d)"
    r"|(производн\w*|интеграл\w*|предел\w*)\s+(от|функци|\S*[x\d(])"
    r"|(объясни|расскажи|как\s+решать|как\s+найти|что\s+такое)\s+.*?(теорем|формул|производн|интеграл|логарифм|"
    r"дискриминант|синус|косинус|тангенс|уравнени|дроб|процент|вероятност|матриц|вектор|прогресси|степен|корень)"
    r"|сколько\s+будет\s+[\d(]", re.I)
SCREEN_RE = re.compile(r"(на\s+экране|с\s+экрана|на\s+фото|на\s+картинке|эту\s+задачу|этот\s+пример)", re.I)

RULES = """ТЫ — РЕПЕТИТОР ПО МАТЕМАТИКЕ, разговорный и терпеливый. Говоришь с учеником голосом.
- Решай ПО ШАГАМ: что дано → какой метод и почему → вычисления → ответ. Каждый шаг — одна-две короткие фразы.
- Формулы пиши просто, чтобы их можно было прочитать вслух: x², √x, ·, дроби через «/» (a/b), без LaTeX и markdown.
- Если ниже есть блок «ТОЧНАЯ ПРОВЕРКА (SymPy)» — твой ответ ОБЯЗАН с ним совпадать; если твоё решение даёт другое —
  ищи ошибку у себя. Не упоминай SymPy, просто дай верный ответ.
- В конце: «Ответ: …» и короткий вопрос ученику — понятно ли, или предложи похожий пример попробовать самому.
- Если ученик прислал свой ответ — проверь его и объясни ошибку, если есть, без готового решения сразу.
- Объяснение теории — простыми словами с одним понятным примером.
Объём — до 12 коротких предложений. По-русски, на «ты»."""

_PFX = re.compile(r"^.*?(реши(ть)?|вычисли|посчитай|упрости|найди|разложи|сократи)\w*\s+(уравнение|пример|выражение|неравенство)?\s*", re.I)


def mode_on() -> bool:
    return _mode["on"] and time.time() - _mode["ts"] < MODE_TTL


def wants(text: str) -> str | None:
    """'on' | 'off' | 'task' | None."""
    t = (text or "").strip()
    if OFF_RE.search(t) and mode_on():
        return "off"
    if ON_RE.search(t):
        return "on"
    if TASK_RE.search(t):
        return "task"
    if mode_on() and len(t) > 1 and not re.search(r"^(открой|закрой|включи музык|погода|который час)", t, re.I):
        return "task"                      # в режиме репетитора всё, что говоришь, — к математике
    return None


# ---------------------------------------------------------------- точная проверка

WORDS = [(r"\bв\s+квадрате\b", "**2"), (r"\bв\s+кубе\b", "**3"), (r"\bквадрат\b", "**2"), (r"\bплюс\b", "+"),
         (r"\bминус\b", "-"), (r"\b(умножить\s+на|умножить|на)\b", "*"), (r"\b(делить\s+на|разделить\s+на)\b", "/"),
         (r"\bикс\b", "x"), (r"\bигрек\b", "y"), (r"\bравно\b", "="), (r"\bкорень\s+из\b", "sqrt "),
         (r"[·×]", "*"), (r"÷", "/"), (r"²", "**2"), (r"³", "**3"), (r"√", "sqrt"), (r"−", "-"), (r"\^", "**"),
         (r"\bsin\b|синус", "sin"), (r"\bcos\b|косинус", "cos"), (r"\btg\b|тангенс", "tan"), (r"\bln\b", "log")]


def _sympy_check(text: str) -> str:
    """Пытается точно решить то, что похоже на формулу. Возвращает строку-результат или ''."""
    try:
        import sympy as sp
        from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                                standard_transformations)
    except Exception:
        return ""
    t = text.lower().replace(",", ".")
    for a, b in WORDS:
        t = re.sub(a, b, t)
    tr = standard_transformations + (implicit_multiplication_application, convert_xor)
    loc = {"x": sp.Symbol("x"), "y": sp.Symbol("y"), "e": sp.E, "pi": sp.pi}

    def P(s: str):
        return parse_expr(s.strip(), local_dict=loc, transformations=tr)

    try:
        m = re.search(r"производн\w*\s+(функции\s+)?(от\s+)?(.+?)(\s+в\s+точке\s+x\s*=\s*([\d.\-]+))?\s*$", t)
        if m:
            f = P(_math_part(m.group(3)))
            d = sp.simplify(sp.diff(f, loc["x"]))
            res = f"f'(x) = {sp.sstr(d)}"
            if m.group(5):
                res += f"; в точке x={m.group(5)}: {sp.nsimplify(d.subs(loc['x'], sp.nsimplify(m.group(5))))}"
            return res
        m = re.search(r"интеграл\w*\s+(от\s+)?(.+?)(\s+от\s+([\d.\-]+|pi)\s+до\s+([\d.\-]+|pi))?\s*$", t)
        if m:
            f = P(_math_part(m.group(2)))
            if m.group(3):
                v = sp.integrate(f, (loc["x"], P(m.group(4)), P(m.group(5))))
                return f"определённый интеграл = {sp.nsimplify(v)} ≈ {float(v):.4g}"
            return f"первообразная = {sp.sstr(sp.integrate(f, loc['x']))} + C"
        m = re.search(r"предел\w*\s+(.+?)\s+при\s+x\s*(->|→|стремится\s+к)\s*([\d.\-]+|бесконечност\w*|oo)", t)
        if m:
            to = sp.oo if m.group(3).startswith(("беск", "oo")) else P(m.group(3))
            return f"предел = {sp.limit(P(_math_part(m.group(1))), loc['x'], to)}"
        expr = _math_part(t)
        if not expr or not re.search(r"\d|x", expr):
            return ""
        if expr.count("=") == 1:
            lhs, rhs = expr.split("=")
            eq = P(lhs) - P(rhs)
            syms = sorted(eq.free_symbols, key=str)
            if not syms:
                return ""
            sol = sp.solve(eq, syms[0])
            return f"{syms[0]} = " + ", ".join(sp.sstr(s) for s in sol) if sol else "решений нет (в действительных/комплексных — проверь)"
        if re.search(r"[<>]", expr):
            sol = sp.solve_univariate_inequality(P(expr), loc["x"], relational=False)
            return f"x ∈ {sol}"
        v = P(expr)
        if v.free_symbols:
            return f"упрощённо: {sp.sstr(sp.simplify(v))}; разложение: {sp.sstr(sp.factor(v))}"
        exact = sp.nsimplify(v)
        return f"= {exact}" + (f" ≈ {float(v):.6g}" if exact != sp.Float(float(v)) and not exact.is_Integer else "")
    except Exception as e:
        log.debug("sympy failed on %r: %s", t, e)
        return ""


# Простая арифметика → мгновенный короткий ответ (без режима репетитора и без мозга).
# Не трогаем то, что требует разбора: переменные, уравнения, «реши/объясни/докажи/упрости/как/почему».
_TUTOR_ONLY = re.compile(
    r"\b(x|икс|игрек|уравнени|неравенств|систем|производн|интеграл|предел|логарифм|функци|"
    r"реши|решить|решите|докажи|упрости|разложи|сократи|объясни|как\s+(решать|найти|посчитать)|"
    r"почему|что\s+такое|по\s+шагам|теорем|формул|дискриминант|вероятност|матриц|вектор|прогресси|уравнение)\b", re.I)


def quick(text: str) -> str | None:
    """Короткий ответ на простую арифметику: «сколько будет 15% от 2400» → «360». None — если это не простой счёт."""
    t = (text or "").strip().lower()
    if not re.search(r"\d", t) or _TUTOR_ONLY.search(t) or "=" in t or re.search(r"[<>]", t):
        return None
    try:
        import sympy as sp
        from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                                standard_transformations)
    except Exception:
        return None
    s = t.replace(",", ".")
    # «A процент(ов) от B» / «A% от B» → A/100*B
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:процент\w*|%)\s*(?:от\s+)?(\d+(?:\.\d+)?)",
               lambda m: f"({m.group(1)}/100*{m.group(2)})", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:процент\w*|%)", lambda m: f"({m.group(1)}/100)", s)
    for a, b in WORDS:
        s = re.sub(a, b, s)
    # оставляем только то, что похоже на выражение
    runs = re.findall(r"[0-9+\-*/().\s]+", s)
    expr = max((r.strip() for r in runs), key=len, default="")
    expr = re.sub(r"\s+", " ", expr).strip()
    if not expr or not re.search(r"\d", expr) or not re.search(r"[+\-*/]", expr):
        return None                                    # просто число без действия — не считаем
    try:
        tr = standard_transformations + (implicit_multiplication_application, convert_xor)
        v = parse_expr(expr, transformations=tr)
        if v.free_symbols:
            return None
        val = float(v)
    except Exception:
        return None
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.4g}".replace(".", ",")


def _math_part(t: str) -> str:
    """Самый длинный кусок, похожий на формулу."""
    t = _PFX.sub("", t)
    runs = re.findall(r"[0-9a-z+\-*/().=<>\s_]+", t)
    runs = [r.strip() for r in runs if re.search(r"\d|\bx\b|x", r) and re.search(r"[\d)x]", r)]
    runs = [re.sub(r"\b(и|от|до|при)\b", " ", r).strip() for r in runs]
    best = max(runs, key=len) if runs else ""
    return best if len(re.sub(r"\s", "", best)) >= 1 else ""


# ---------------------------------------------------------------- ответ

async def stream(user_text: str):
    import memory
    import persona
    import reader
    kind = wants(user_text)
    if kind == "on":
        _mode.update(on=True, ts=time.time())
        yield {"brain": "command"}
        yield ("[joy] Режим репетитора по математике включён. Диктуй задачу, пример или тему — разберём по шагам. "
               "Можно сказать «реши задачу на экране». Чтобы выйти — «хватит математики».")
        return
    if kind == "off":
        _mode.update(on=False)
        yield {"brain": "command"}
        yield "[calm] Выключил режим математики. Возвращайся, когда понадобится."
        return
    if mode_on():
        _mode["ts"] = time.time()
    image = None
    if SCREEN_RE.search(user_text):
        import screen
        try:
            image = screen.recent() or await asyncio.to_thread(screen.capture)
            screen.forget()
        except Exception as e:
            log.warning("math screen failed: %s", e)
    check = "" if image else await asyncio.to_thread(_sympy_check, user_text)
    p = persona.current()
    sysmsg = p["character"] + "\n\n" + RULES + f"\nТы — {p['name']}. Без эмодзи."
    msgs = [{"role": "system", "content": sysmsg}]
    msgs += memory.context_messages(persona.current_key())[-6:]       # разговор: помнит прошлые шаги
    content = user_text
    if check:
        content += f"\n\nТОЧНАЯ ПРОВЕРКА (SymPy): {check}"
    um = {"role": "user", "content": content}
    if image:
        um["content"] += "\n\n[Задача — на приложенном снимке экрана.]"
        um["images"] = [image]
    msgs.append(um)
    yield {"status": "Решаю по шагам…"}
    async for piece in reader._brain(msgs, bool(image), max_tokens=1800):
        yield piece
