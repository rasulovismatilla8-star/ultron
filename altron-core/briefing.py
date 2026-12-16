"""Утренний брифинг по «доброе утро»: погода, план, что сделала команда, новости, лимит."""
from __future__ import annotations

import re
import time

WANT_RE = re.compile(r"^\W*(ультрон\W+|альтрон\W+)?(доброе утро|утренн\w*\s+(брифинг|сводк\w*)|брифинг|"
                     r"что у нас (сегодня|на сегодня)|сводк\w* на сегодня)\W*$", re.I)


def wants(text: str) -> bool:
    return bool(WANT_RE.search((text or "").strip()))


async def morning() -> str:
    import agentroom
    import dashboard
    import news
    import planner
    parts = []
    try:
        w = await dashboard.weather()
    except Exception:
        w = None
    name = dashboard.user_name()
    parts.append(f"[joy] Доброе утро{', ' + name if name else ''}.")
    if w:
        parts.append(f"{w['city']}: сейчас {w['temp']}°, {str(w['text']).lower()}.")
    plan = [p for p in planner.plan() if not p.get("done")]
    if plan:
        parts.append(f"В плане {len(plan)}: " + "; ".join(p["text"] for p in plan[:3]) + ".")
    else:
        parts.append("План на сегодня пока пуст.")
    day = time.time() - 36 * 3600
    done = [h for h in agentroom.state().get("history", []) if h.get("ts", 0) > day and h.get("ok")]
    if done:
        parts.append(f"Команда агентов недавно закончила: {done[-1]['task'][:80]}.")
    uz = await news.headlines("uz", 1)
    if uz:
        parts.append("В Узбекистане: " + uz[0].rstrip(".") + ".")
    q = await agentroom.quota()
    if q:
        parts.append(f"Бесплатных запросов на сегодня: {q['remaining']} из {q['limit']}.")
    parts.append("С чего начнём?")
    return " ".join(parts)
