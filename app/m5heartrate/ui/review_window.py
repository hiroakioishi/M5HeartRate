"""保存した CSV を読み込んでグラフで再表示するウィンドウ。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..recorder import load_csv
from .graph_widget import GraphWidget


class ReviewWindow(QMainWindow):
    def __init__(self, csv_path: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.csv_path = Path(csv_path)
        self.setWindowTitle(f"記録の表示 - {self.csv_path.name}")  # アイコンは QApplication から継承
        self.resize(1100, 750)

        self.graph = GraphWidget(live=False)
        self.summary = QLabel()
        png_btn = QPushButton("PNG 保存")
        png_btn.clicked.connect(self._save_png)
        fit_btn = QPushButton("全体表示")
        fit_btn.clicked.connect(self.graph.fit_all)

        top = QHBoxLayout()
        top.addWidget(self.summary, 1)
        top.addWidget(fit_btn)
        top.addWidget(png_btn)
        layout = QVBoxLayout()
        layout.addLayout(top)
        layout.addWidget(self.graph, 1)
        central = QWidget()
        central.setLayout(layout)
        self.setCentralWidget(central)

        self._load()

    def _load(self) -> None:
        messages = load_csv(self.csv_path)
        if not messages:
            self.summary.setText("データがありません")
            return
        t0 = messages[0].pc_time
        raw = [m for m in messages if m.type == "raw"]
        vital = [m for m in messages if m.type == "vital"]
        beats = sum(1 for m in messages if m.type == "beat")

        if raw:
            x = np.array([m.pc_time - t0 for m in raw])
            self.graph.set_series("ir", x, np.array([m.ir for m in raw], dtype=float))
            self.graph.set_series("red", x, np.array([m.red for m in raw], dtype=float))
        if vital:
            x = np.array([m.pc_time - t0 for m in vital])
            bpm = np.array([m.bpm if (m.bpm or 0) > 0 else np.nan for m in vital], dtype=float)
            spo2 = np.array([m.spo2 if (m.spo2 or 0) > 0 else np.nan for m in vital], dtype=float)
            self.graph.set_series("bpm", x, bpm)
            self.graph.set_series("spo2", x, spo2)
            valid = bpm[~np.isnan(bpm)]
            avg_bpm = f"{valid.mean():.1f}" if valid.size else "-"
        else:
            avg_bpm = "-"
        self.graph.fit_all()

        duration = messages[-1].pc_time - t0
        self.summary.setText(
            f"時間 {duration:.1f} 秒　/　サンプル {len(messages)}　/　拍動 {beats} 回　/　平均 BPM {avg_bpm}"
        )

    def _save_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "グラフを PNG で保存", str(self.csv_path.with_suffix(".png")), "PNG (*.png)"
        )
        if path and not self.graph.grab().save(path):
            QMessageBox.warning(self, "保存失敗", f"保存できませんでした: {path}")
