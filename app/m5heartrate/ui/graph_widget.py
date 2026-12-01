"""IR / Red / BPM / SpO2 のグラフ（pyqtgraph）。ライブ表示と記録の再表示で共用する。"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg

# (キー, 縦軸ラベル, 線の色)
# IR / Red は MAX30100 の AD 変換値（16bit カウント値）で物理単位が無いため [counts] と表記
PLOT_DEFS = (
    ("ir", "IR [counts]", "#4fc3f7"),
    ("red", "Red [counts]", "#ef5350"),
    ("bpm", "心拍数 [BPM]", "#f5f5f5"),
    ("spo2", "SpO2 [%]", "#26c6da"),
)
GRAPH_KEYS = tuple(k for k, _, _ in PLOT_DEFS)
COLORS = {k: c for k, _, c in PLOT_DEFS}
POINT_COLOR = "#ffd600"  # 点（頂点）の色: 黄色
# 数値ラベルは常に表示するが、記録全体を表示した時など点が極端に多い場合は
# 描画が重くなるため省略する（ライブ表示 5 分 = 300 点までは必ず表示される）
MAX_POINT_LABELS = 300


class _PointLabels:
    """プロット上の各点に数値ラベルを表示する。表示範囲内の点が多すぎる場合は隠す。"""

    def __init__(self, plot: pg.PlotItem, color: str, fmt: str, max_labels: int) -> None:
        self.plot = plot
        self.color = color
        self.fmt = fmt
        self.max_labels = max_labels
        self.items: list[pg.TextItem] = []
        self.x = np.zeros(0)
        self.y = np.zeros(0)

    def set_data(self, x: np.ndarray, y: np.ndarray) -> None:
        self.x = np.asarray(x, dtype=float)
        self.y = np.asarray(y, dtype=float)
        self.update()

    def update(self) -> None:
        (x_min, x_max), _ = self.plot.viewRange()
        mask = (self.x >= x_min) & (self.x <= x_max) & ~np.isnan(self.y)
        xs, ys = self.x[mask], self.y[mask]
        if len(xs) > self.max_labels:
            xs, ys = xs[:0], ys[:0]  # 多すぎると描画が重くなるので点だけにする
        while len(self.items) < len(xs):
            item = pg.TextItem(color=self.color, anchor=(0.5, 1.3))
            self.plot.addItem(item, ignoreBounds=True)
            self.items.append(item)
        for i, item in enumerate(self.items):
            if i < len(xs):
                text = self.fmt.format(ys[i])
                if item.toPlainText() != text:
                    item.setText(text)
                item.setPos(xs[i], ys[i])
                item.show()
            else:
                item.hide()


class GraphWidget(pg.GraphicsLayoutWidget):
    def __init__(self, live: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.plots: dict[str, pg.PlotItem] = {}
        self.curves: dict[str, pg.PlotDataItem] = {}
        self._labels: dict[str, _PointLabels] = {}
        self._visible = {k: True for k in GRAPH_KEYS}

        first: pg.PlotItem | None = None
        for key, label, color in PLOT_DEFS:
            plot = pg.PlotItem()
            plot.setLabel("left", label)
            plot.showGrid(x=True, y=True, alpha=0.2)
            plot.setDownsampling(auto=True, mode="peak")
            plot.setClipToView(True)
            plot.setMouseEnabled(x=not live, y=True)
            plot.getAxis("left").setWidth(70)
            if first is None:
                first = plot
            else:
                plot.setXLink(first)
            self.plots[key] = plot
            self.curves[key] = plot.plot(pen=pg.mkPen(color, width=1.5), connect="finite")
        self._relayout()

        # 心拍数・SpO2 は 1 秒ごとの値なので、各点に黄色い丸印と数値（小数点以下 1 桁）を表示
        self.enable_point_labels("bpm", fmt="{:.1f}", max_labels=MAX_POINT_LABELS)
        self.enable_point_labels("spo2", fmt="{:.1f}", max_labels=MAX_POINT_LABELS)

    # --- 点と数値ラベル -------------------------------------------------------
    def enable_point_labels(self, key: str, fmt: str, max_labels: int) -> None:
        color = COLORS[key]
        curve = self.curves[key]
        curve.setSymbol("o")
        curve.setSymbolSize(7)
        curve.setSymbolBrush(POINT_COLOR)
        curve.setSymbolPen(None)
        # 最上部の点の数値がはみ出さないよう、縦方向の余白を広めにとる
        self.plots[key].getViewBox().setDefaultPadding(0.3)
        labels = _PointLabels(self.plots[key], color, fmt, max_labels)
        self._labels[key] = labels
        self.plots[key].sigRangeChanged.connect(lambda *_: labels.update())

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
                plot.setLabel("bottom", "時間 [s]")
            else:
                plot.getAxis("bottom").showLabel(False)
            self.ci.addItem(plot, row=row, col=0)

    # --- データ -------------------------------------------------------------
    def set_series(self, key: str, x: np.ndarray, y: np.ndarray) -> None:
        self.curves[key].setData(x, y)
        if key in self._labels:
            self._labels[key].set_data(x, y)

    def set_x_range(self, x_min: float, x_max: float) -> None:
        self.plots[GRAPH_KEYS[0]].setXRange(x_min, x_max, padding=0)

    def auto_scale(self) -> None:
        for plot in self.plots.values():
            plot.enableAutoRange(axis="y")

    def fit_all(self) -> None:
        for plot in self.plots.values():
            plot.enableAutoRange()

    def clear_data(self) -> None:
        for key in GRAPH_KEYS:
            self.set_series(key, np.zeros(0), np.zeros(0))
