"""Фильтр повторов: не даёт ассистенту слово в слово повторять свои недавние фразы.

Маленькая нейросеть любит копировать то, что видит в истории разговора («твой космос расширяется…»).
Фильтр собирает ответ по предложениям и выкидывает те, что почти совпадают с недавними ответами.
Блоки кода не трогает.
"""
import difflib
import re

_SENT_END = re.compile(r"(?<=[.!?…])\s+")


def _norm(s: str) -> str:
    s = re.sub(r"[^\w\s]", " ", s.lower().replace("ё", "е"))
    return re.sub(r"\s+", " ", s).strip()


class Guard:
    MIN_LEN = 14       # короткие фразы («Привет!», «Понял.») не трогаем
    SIMILAR = 0.8

    def __init__(self, recent_replies: list):
        self.recent = []
        for r in recent_replies:
            for s in _SENT_END.split(r or ""):
                n = _norm(s)
                if len(n) >= self.MIN_LEN:
                    self.recent.append(n)
        self.buf = ""
        self.code = False
        self.kept = 0
        self.dropped = 0

    def is_repeat(self, sentence: str) -> bool:
        n = _norm(sentence)
        if len(n) < self.MIN_LEN:
            return False
        return any(n == r or difflib.SequenceMatcher(None, n, r).ratio() >= self.SIMILAR for r in self.recent)

    def _take(self, sentence: str, out: list):
        if self.is_repeat(sentence):
            self.dropped += 1
        else:
            self.kept += 1
            out.append(sentence)

    def feed(self, text: str) -> str:
        """Принимает кусок текста, возвращает то, что можно показывать/озвучивать (по готовым предложениям)."""
        if self.code:
            return text
        self.buf += text
        if "```" in self.buf:          # ответ с кодом — дальше ничего не фильтруем
            self.code, out, self.buf = True, self.buf, ""
            self.kept += 1
            return out
        parts = _SENT_END.split(self.buf)
        complete, self.buf = parts[:-1], parts[-1]
        out = []
        for s in complete:
            self._take(s, out)
        return "".join(x + " " for x in out)

    def flush(self) -> str:
        s, self.buf = self.buf, ""
        if not s.strip():
            return ""
        if self.code:
            return s
        out = []
        self._take(s, out)
        return "".join(out)

    def mostly_repeated(self) -> bool:
        """Повторился почти весь ответ — его стоит переписать заново."""
        return self.dropped > 0 and self.kept <= 1
