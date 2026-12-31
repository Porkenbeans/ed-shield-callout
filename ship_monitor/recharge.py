"""Time to full from recent, uninterrupted increases in shield percentage."""
from __future__ import annotations

from collections import deque
from statistics import median


class ShieldRecharge:
    def __init__(self):
        self.online: bool | None = None
        self._reported_down = False
        self._gains: deque[tuple[float, float]] = deque(maxlen=32)
        self._peak: float | None = None

    @property
    def recharging(self) -> bool:
        return bool(self._gains)

    def update(self, now: float, pct: float, shields_up: bool | None) -> int | None:
        # A missing flag is not a restoration. Percentage-only sources use a
        # small dead band so readings near zero cannot repeatedly trigger effects.
        if shields_up is not None:
            self._reported_down = not shields_up
        self.online = not self._reported_down and pct > (0.5 if self.online is False else 0.05)
        # The broken-shield rebuild rate need not match the online recharge rate.
        if not self.online or pct >= 99.95:
            self._gains.clear()
            self._peak = None
            return None
        if self._peak is None or pct < self._peak - 0.002:
            self._gains.clear()
            self._peak = pct
            return None
        if self._gains and now - self._gains[-1][0] >= 1.5:
            self._gains.clear()

        # Fit only actual increases: a hold before recharge and repeated readings
        # between game ticks should not lengthen the estimate. Reject tiny jitter.
        if pct > self._peak + 0.0001:
            self._peak = pct
            if not self._gains or now - self._gains[-1][0] >= 0.2:
                self._gains.append((now, pct))
        while self._gains and now - self._gains[0][0] > 6:
            self._gains.popleft()
        if len(self._gains) < 3:
            return None
        start, low = self._gains[0]
        end, high = self._gains[-1]
        if end - start < 2 or high - low < 0.01:
            return None
        # Median of longer baselines dampens uneven tick intervals and keeps
        # the result independent of the reader's configured polling frequency.
        rate = median((high - level) / (end - t) for t, level in self._gains if end - t >= 1)
        return max(1, round((100 - pct) / rate))
