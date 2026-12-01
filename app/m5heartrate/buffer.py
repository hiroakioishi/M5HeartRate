"""グラフ表示用の時系列リングバッファ（numpy）。"""

from __future__ import annotations

import numpy as np


class TimeSeriesBuffer:
    """時刻 t（単調増加）と複数列の値を固定容量で保持する。"""

    def __init__(self, capacity: int, columns: int = 1) -> None:
        self._cap = capacity
        self._t = np.zeros(capacity)
        self._v = np.zeros((capacity, columns))
        self._i = 0
        self._n = 0

    def __len__(self) -> int:
        return self._n

    def append(self, t: float, *values: float) -> None:
        self._t[self._i] = t
        self._v[self._i] = values
        self._i = (self._i + 1) % self._cap
        self._n = min(self._n + 1, self._cap)

    def clear(self) -> None:
        self._i = 0
        self._n = 0

    def ordered(self) -> tuple[np.ndarray, np.ndarray]:
        if self._n < self._cap:
            return self._t[: self._n], self._v[: self._n]
        idx = np.r_[self._i : self._cap, 0 : self._i]
        return self._t[idx], self._v[idx]

    def since(self, t_min: float) -> tuple[np.ndarray, np.ndarray]:
        t, v = self.ordered()
        start = int(np.searchsorted(t, t_min, side="left"))
        return t[start:], v[start:]
