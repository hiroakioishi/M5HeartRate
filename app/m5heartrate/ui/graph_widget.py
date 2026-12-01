"""IR / Red / BPM / SpO2 のグラフ（pyqtgraph）。ライブ表示と記録の再表示で共用する。"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg

# (キー, 縦軸ラベル, 線の色)
PLOT_DEFS = (
    ("ir", "IR", "#4fc3f7"),
    ("red", "Red", "#ef5350"),
    ("bpm", "BPM", "#f5f5f5"),
    ("spo2", "SpO2 (%)", "#26c6da"),
)
GRAPH_KEYS = tuple(k for k, _, _ in PLOT_DEFS)


class GraphWidget(pg.GraphicsLayoutWidget):
    def __init__(self, live: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.plots: dict[str, pg.PlotItem] = {}
        self.curves: dict[str, pg.PlotDataItem] = {}
        self._visible = {k: True for k in GRAPH_KEYS}

        first: pg.PlotItem | None = None
        for key, label, color in PLOT_DEFS:
            plot = pg.PlotItem()
            plot.setLabel("left", label)
            plot.showGrid(x=True, y=True, alpha=0.2)
            plot.setDownsampling(auto=True, mode="peak")
            plot.setClipToView(True)
            plot.setMouseEnabled(x=not live, y=True)
            plot.getAxis("left").setWidth(60)
            if first is None:
                first = plot
            else:
                plot.setXLink(first)
            self.plots[key] = plot
            self.curves[key] = plot.plot(pen=pg.mkPen(color, width=1.5), connect="finite")
        self._relayout()

    # --- 表示・非表示 ---------------------------------------------------------
    def set_plot_visible(self, key: str, visible: bool) -> None:
        if self._visible.get(key) == visible:
            return
        self._visible[key] = visible
        self._relayout()

    def _relayout(self) -> None:
        for plot in self.plots.values():
            if plot.scene() is not None:
                self.ci.removeItem(plot)
        visible_keys = [k for k in GRAPH_KEYS if self._visible[k]]
        for row, key in enumerate(visible_keys):
            plot = self.plots[key]
            if row == len(visible_keys) - 1:
                plot.setLabel("bottom", "時間 (s)")
            else:
                plot.getAxis("bottom").showLabel(False)
            self.ci.addItem(plot, row=row, col=0)

    # --- データ -------------------------------------------------------------
    def set_series(self, key: str, x: np.ndarray, y: np.ndarray) -> None:
        self.curves[key].setData(x, y)

    def set_x_range(self, x_min: float, x_max: float) -> None:
        self.plots[GRAPH_KEYS[0]].setXRange(x_min, x_max, padding=0)

    def auto_scale(self) -> None:
        for plot in self.plots.values():
            plot.enableAutoRange(axis="y")

    def fit_all(self) -> None:
        for plot in self.plots.values():
            plot.enableAutoRange()

    def clear_data(self) -> None:
        for curve in self.curves.values():
            curve.setData([], [])
