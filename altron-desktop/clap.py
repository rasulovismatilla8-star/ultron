"""Активация двумя хлопками.

Работает на том же звуке микрофона, что и слово «Ультрон» (16 кГц, блоки по 0,1 с), только numpy —
нагрузка на процессор ничтожная (~0,1 мс на блок).

Чем хлопок отличается от речи и музыки:
  1) резкий удар: за 10–20 мс громкость вырастает во много раз относительно предыдущих 30 мс;
  2) широкий спектр: заметная доля высоких частот (у гласных речи энергия в основном ниже 1 кГц);
  3) короткий: через 100–120 мс звук ослабевает хотя бы втрое (эхо комнаты допускается — у гласной или ноты так не бывает);
  4) перед первым хлопком 0,3 с относительно тихо (музыка и разговор звучат сплошь);
  5) ровно ДВА удара с промежутком 0,15–0,8 с; третий удар отменяет команду (ритм, аплодисменты, барабаны).
Чувствительность 0..1 (CLAP_SENSITIVITY) меняет пороги. Причины отказа громких ударов пишутся в журнал (debug).
"""
from collections import deque

import numpy as np

FRAME = 160            # 10 мс при 16 кГц


class ClapDetector:
    def __init__(self, sensitivity: float = 0.5):
        self.set_sensitivity(sensitivity)
        self.floor = 150.0                     # уровень фона (RMS int16)
        self.t = 0                             # время в кадрах по 10 мс
        self.E = deque(maxlen=120)             # энергии последних 1,2 с
        self.pending = []                      # удары, ждущие проверки «короткий ли»: {"t", "peak", "hf", "quiet"}
        self.claps = []                        # подтверждённые хлопки: (t, peak)
        self.fire_at = None
        self.last_fire = -10_000
        self.debug = deque(maxlen=20)          # (время, текст) — почему громкий удар не засчитан

    def set_sensitivity(self, s: float):
        s = max(0.0, min(1.0, float(s)))
        self.s = s
        self.rise = 6.0 - 3.5 * s              # во сколько раз удар громче фона: 6× (строго) … 2.5× (чутко)
        self.jump = 3.2 - 1.2 * s              # и во сколько раз громче, чем 30 мс назад
        self.abs_min = 900 - 700 * s           # минимальная громкость удара (RMS int16): 900 … 200
        self.hf_min = 0.40 - 0.25 * s          # доля высоких частот: 0,40 … 0,15
        self.decay = 0.30 + 0.15 * s           # через 120 мс должно остаться не больше этой доли пика

    @staticmethod
    def _features(x: np.ndarray):
        x = x.astype(np.float32)
        e = float(np.sqrt(np.mean(x * x))) + 1e-6
        d = np.diff(x)                          # первая разность ≈ фильтр высоких частот
        return e, float(np.sqrt(np.mean(d * d))) / e

    def feed(self, block: np.ndarray) -> bool:
        """Кормить блоками int16. True — услышаны два хлопка (срабатывает один раз)."""
        fired = False
        for i in range(0, len(block) - FRAME + 1, FRAME):
            fired |= self._frame(block[i:i + FRAME])
        return fired

    def _note(self, why: str, e: float):
        self.debug.append((self.t, f"{why} (громкость {e:.0f}, фон {self.floor:.0f})"))

    def _frame(self, x: np.ndarray) -> bool:
        self.t += 1
        e, hf = self._features(x)
        E = self.E
        # 1) начало удара
        if len(E) >= 30 and e > self.abs_min and e > self.floor * self.rise:
            ref = min(list(E)[-3:])
            busy = self.pending and self.t - self.pending[-1]["t"] < 6
            if e > ref * self.jump and not busy:
                before = list(E)[-31:-1]
                quiet = float(np.mean(before)) < e / 4.5
                self.pending.append({"t": self.t, "peak": e, "hf": hf, "quiet": quiet})
        # пик и «яркость» уточняем в следующие 3 кадра
        for p in self.pending:
            if self.t - p["t"] <= 3:
                p["peak"] = max(p["peak"], e)
                p["hf"] = max(p["hf"], hf)
        # 2) проверка через 120 мс: удар короткий?
        for p in [p for p in self.pending if self.t - p["t"] >= 12]:
            self.pending.remove(p)
            tail = float(np.mean(list(E)[-3:] + [e]))
            if p["hf"] < self.hf_min:
                self._note("глухой звук, мало высоких частот", p["peak"])
            elif tail > p["peak"] * self.decay:
                self._note("звучит долго — не хлопок", p["peak"])
            elif not p["quiet"] and not self.claps:
                self._note("перед ударом было шумно", p["peak"])
            else:
                self._on_clap(p["t"], p["peak"])
        # фон обновляем только тихими кадрами
        if not self.pending and e < self.floor * 2.5:
            self.floor = 0.97 * self.floor + 0.03 * max(e, 30.0)
        E.append(e)
        # 3) решение: два удара, а потом 0,55 с — ни третьего удара, ни сплошного звука
        fired = False
        if self.fire_at is not None and self.t >= self.fire_at:
            peak2 = self.claps[-1][1] if self.claps else 1
            if len(self.claps) == 2 and float(np.mean(list(E)[-5:])) < peak2 * 0.25:
                if self.t - self.last_fire > 150:
                    self.last_fire = self.t
                    fired = True
            elif len(self.claps) == 2:
                self._note("после хлопков пошёл сплошной звук", peak2)
            self.claps, self.fire_at = [], None
        if self.claps and self.fire_at is None and self.t - self.claps[-1][0] > 85:
            self.claps = []                     # второго хлопка не было
        return fired

    def _on_clap(self, t: int, peak: float):
        self.claps = [c for c in self.claps if t - c[0] <= 85]
        if self.claps and t - self.claps[-1][0] < 15:
            return                              # слишком близко — это тот же хлопок (эхо)
        self.claps.append((t, peak))
        if len(self.claps) == 2:
            gap = t - self.claps[0][0]
            if 15 <= gap <= 80:
                self.fire_at = t + 55            # ждём 0,55 с: успеть заметить третий удар
            else:
                self.claps = self.claps[-1:]
        elif len(self.claps) > 2:
            self._note("третий удар — это ритм, а не команда", peak)
            self.claps, self.fire_at = [], None
