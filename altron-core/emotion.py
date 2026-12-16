"""Эмоции вместо «стикеров».

Модель начинает ответ (или новую мысль) с тега эмоции: «[joy] Отлично!». Этот фильтр на лету
вырезает из потока теги, эмодзи и ремарки вроде «*улыбается*» — чтобы голос не читал их вслух —
и превращает их в событие «эмоция». Эмоция меняет цвет и движение ядра и интонацию голоса.
"""
import re

from persona import EMOTIONS

# Эмодзи и ремарки, которые модель всё-таки вставила, → эмоция
EMOJI_MOOD = {
    "😊": "joy", "🙂": "joy", "😀": "joy", "😃": "joy", "😁": "joy", "🥰": "joy", "❤": "joy", "👍": "joy",
    "😄": "amused", "😆": "amused", "😂": "amused", "🤣": "amused", "😏": "amused", "😉": "amused", "😜": "amused",
    "😮": "surprised", "😲": "surprised", "😯": "surprised", "🤯": "surprised", "😳": "surprised", "‼": "surprised",
    "🤔": "curious", "🧐": "curious",
    "😎": "proud", "💪": "proud", "🏆": "proud",
    "😌": "calm", "🙏": "calm",
    "😢": "sad", "😔": "sad", "😞": "sad", "😭": "sad", "💔": "sad",
    "🤗": "concern", "🫂": "concern",
    "😠": "angry", "😡": "angry", "🤬": "angry", "😤": "angry",
    "😐": "cold", "😑": "cold",
}
WORD_MOOD = [
    (r"улыб|смеё|смее|хихик|усмех|ухмыл|подмиг|laugh|smile|grin|wink", "amused"),
    (r"радост|рад\b|happy|joy", "joy"),
    (r"удивл|ахает|surpris|gasp", "surprised"),
    (r"задумч|думает|размышл|think|ponder", "curious"),
    (r"вздых|груст|печал|sigh|sad", "sad"),
    (r"обним|сочувств|hug", "concern"),
    (r"злит|сердит|раздраж|angr|annoy", "angry"),
    (r"гордо|горд|proud", "proud"),
    (r"спокойн|мягко|calm|gentl", "calm"),
    (r"холодн|cold", "cold"),
]
RU_TAGS = {v: k for k, v in EMOTIONS.items()}
RU_TAGS.update({"веселье": "amused", "радость": "joy", "удивление": "surprised", "интерес": "curious",
                "гордость": "proud", "спокойствие": "calm", "грусть": "sad", "сочувствие": "concern",
                "злость": "angry", "раздражение": "angry", "холод": "cold", "нейтрально": "neutral"})

EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍‼⁉™ℹ↔-↪"
    "⌚-⏿▪-◾⤴⤵〰〽㊗㊙]+")
TAG_RE = re.compile(r"\[\s*([A-Za-zА-Яа-яЁё_-]{2,16})\s*\]")
ACTION_RE = re.compile(r"\*([^*\n]{1,60})\*")
PAREN_ACTION_RE = re.compile(r"\((?:[^()]{0,30}\b)?(улыба\w*|смеётся|смеется|подмигива\w*|вздыха\w*|"
                             r"ухмыля\w*|задумчиво|обнимает|smiles?|laughs?|winks?|sighs?)[^()]{0,30}\)", re.I)


ALL_RE = re.compile(
    r"[ \t]*(?:" + TAG_RE.pattern.replace("([", "(?P<tag>[", 1)
    + "|" + ACTION_RE.pattern.replace("(", "(?P<act>", 1)
    + "|" + PAREN_ACTION_RE.pattern.replace(r"(улыба", r"(?P<par>улыба", 1)
    + "|(?P<emo>" + EMOJI_RE.pattern + "))", re.I)


def mood_of_word(word: str) -> str | None:
    w = word.strip().lower()
    if w in EMOTIONS:
        return w
    if w in RU_TAGS:
        return RU_TAGS[w]
    for rx, mood in WORD_MOOD:
        if re.search(rx, w):
            return mood
    return None


def clean(text: str) -> tuple[str, str | None]:
    """Разом чистит готовый текст: (текст без тегов/эмодзи/ремарок, первая найденная эмоция)."""
    f = Filter()
    out = f.feed(text) + f.flush()
    return "".join(x for x in out if isinstance(x, str)).strip(), f.first


class Filter:
    """Потоковый фильтр. feed(кусок) → список: строки текста и dict {"emotion": ...}."""

    HOLD = 64  # сколько символов можно придержать, ожидая закрытия «[…]» или «*…*»

    def __init__(self):
        self.buf = ""
        self.first: str | None = None
        self.last: str | None = None
        self.started = False
        self.in_code = False

    def _mood(self, mood: str | None, out: list):
        if mood and mood != self.last:
            self.last = mood
            self.first = self.first or mood
            out.append({"emotion": mood})

    def _process(self, s: str, out: list) -> str:
        """Вырезает теги, ремарки и эмодзи по порядку их появления в тексте."""
        def one(m):
            if m.group("tag"):
                mood = mood_of_word(m.group("tag"))
                if not mood:
                    return m.group(0)        # обычные квадратные скобки — оставляем
                self._mood(mood, out)
            elif m.group("act"):
                mood = mood_of_word(m.group("act"))
                if not mood:   # это не ремарка, а *выделенное* слово — слово оставляем
                    return m.group(0)[:len(m.group(0)) - len(m.group(0).lstrip())] + m.group("act")
                self._mood(mood, out)
            elif m.group("par"):
                self._mood(mood_of_word(m.group("par")), out)
            else:
                for c in m.group("emo"):
                    if c in EMOJI_MOOD:
                        self._mood(EMOJI_MOOD[c], out)
                        break
            return ""

        return ALL_RE.sub(one, s)

    FENCE = "```"

    def _text(self, s: str, out: list):
        """Обычный текст (вне блоков кода). Код в `обратных кавычках` внутри фразы не трогаем."""
        parts = re.split(r"(`[^`\n]+`)", s)
        text = "".join(p if (len(p) > 1 and p[0] == "`" and p[-1] == "`") else self._process(p, out) for p in parts)
        if not self.started:
            text = text.lstrip(" ,:—-\n")
        text = re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", text)
        if text:
            self.started = True
            out.append(text)

    def _raw(self, s: str, out: list):
        """Блок кода — дословно, без всякой обработки (в коде полно звёздочек и скобок)."""
        if s:
            self.started = True
            out.append(s)

    def feed(self, piece: str) -> list:
        self.buf += piece
        out: list = []
        while self.buf:
            if self.in_code:
                i = self.buf.find(self.FENCE)
                if i < 0:
                    cut = len(self.buf) - 2          # «``» может оказаться началом закрывающих кавычек
                    if cut > 0:
                        self._raw(self.buf[:cut], out)
                        self.buf = self.buf[cut:]
                    break
                self._raw(self.buf[:i + 3], out)
                self.buf = self.buf[i + 3:]
                self.in_code = False
                continue
            i = self.buf.find(self.FENCE)
            if i >= 0:
                self._text(self.buf[:i], out)
                self._raw(self.FENCE, out)
                self.buf = self.buf[i + 3:]
                self.in_code = True
                continue
            # обычный текст: придерживаем хвост, если в нём начался незакрытый тег, ремарка или код
            cut = len(self.buf)
            for opener, closer in (("[", "]"), ("(", ")")):
                j = self.buf.rfind(opener)
                if j >= 0 and closer not in self.buf[j + 1:] and len(self.buf) - j < self.HOLD:
                    cut = min(cut, j)
            if self.buf.count("*") % 2:  # незакрытая ремарка *…*
                j = self.buf.rfind("*")
                if len(self.buf) - j < self.HOLD:
                    cut = min(cut, j)
            ticks = len(self.buf) - len(self.buf.rstrip("`"))
            if ticks:                     # может начаться блок кода ```
                cut = min(cut, len(self.buf) - ticks)
            if self.buf.count("`") % 2:   # незакрытый `код` внутри фразы
                j = self.buf.rfind("`")
                if len(self.buf) - j < self.HOLD:
                    cut = min(cut, j)
            ready, self.buf = self.buf[:cut], self.buf[cut:]
            if ready:
                self._text(ready, out)
            break
        return out

    def flush(self) -> list:
        out: list = []
        if self.buf:
            if self.in_code:
                self._raw(self.buf, out)
            else:
                self._text(self.buf, out)
            self.buf = ""
        return out
