"""メインウィンドウ。画面構成は notes/仕様.md §6.1。"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..beeper import Beeper
from ..buffer import TimeSeriesBuffer
from ..osc_sender import DEFAULT_ADDRESSES, VALUE_KEYS, OscSender, OscTarget
from ..protocol import Message
from ..recorder import Recorder, default_filename
from ..settings import AppSettings
from ..sources import SerialSource, SimulatorSource, Source, UdpSource, list_serial_ports
from .graph_widget import GRAPH_KEYS, GraphWidget
from .review_window import ReviewWindow

log = logging.getLogger(__name__)

VALUE_LABELS = {
    "bpm": "心拍数 [BPM]",
    "spo2": "SpO2 [%]",
    "ir": "IR [counts]",
    "red": "Red [counts]",
    "beat": "拍動 [回]",
    "finger": "指検出 [0/1]",
}
RAW_UNIT_TIP = "MAX30100 の AD 変換値（16bit カウント値）。物理単位はありません。"
SOURCE_ITEMS = (("USB Serial", "serial"), ("Wi-Fi UDP", "udp"), ("シミュレーター", "simulator"))
GRAPH_WINDOWS = (10, 30, 60, 300)
BAUDRATES = ("115200", "230400", "460800", "921600")
RAW_BUFFER_SECONDS = 320
HEART_ON = "color: #ff1744;"
HEART_OFF = "color: #4a2a2a;"


class SourceBridge(QObject):
    """受信スレッドのコールバックを Qt Signal に変換する（GUI スレッドへキューイングされる）。"""

    message = Signal(object)
    status = Signal(str, str)


class MainWindow(QMainWindow):
    def __init__(self, settings_path: Path) -> None:
        super().__init__()
        self.setWindowTitle("M5HeartRate")
        self.resize(1400, 860)

        self.settings_path = settings_path
        self.settings = AppSettings.load(settings_path)
        self.osc = OscSender()
        self.recorder = Recorder()
        self.beeper = Beeper()
        self.source: Source | None = None
        self.bridge = SourceBridge()
        self.bridge.message.connect(self._on_message)
        self.bridge.status.connect(self._on_status)

        self.t0 = time.time()
        self.raw_buf = TimeSeriesBuffer(50 * RAW_BUFFER_SECONDS, columns=2)
        self.vital_buf = TimeSeriesBuffer(10 * RAW_BUFFER_SECONDS, columns=2)
        self.latest: dict[str, object] = {}
        self.beat_count = 0
        self.msg_count = 0
        self._last_msg_count = 0
        self._review_windows: list[ReviewWindow] = []

        self._build_ui()
        self._apply_settings_to_ui()

        self.graph_timer = QTimer(self, interval=33, timeout=self._on_graph_tick)
        self.graph_timer.start()
        self.status_timer = QTimer(self, interval=1000, timeout=self._on_status_tick)
        self.status_timer.start()

    # ======================================================================
    # UI 構築
    # ======================================================================
    def _build_ui(self) -> None:
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.addWidget(self._build_current_group())
        side_layout.addWidget(self._build_connection_group())
        side_layout.addWidget(self._build_values_group())
        side_layout.addWidget(self._build_osc_group())
        side_layout.addWidget(self._build_record_group())
        side_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(side)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(470)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(scroll)
        splitter.addWidget(self._build_graph_area())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([480, 920])
        self.setCentralWidget(splitter)

        self.status_label = QLabel()
        self.statusBar().addPermanentWidget(self.status_label, 1)

    def _build_current_group(self) -> QGroupBox:
        box = QGroupBox("現在値")
        big = QFont()
        big.setPointSize(36)
        big.setBold(True)
        mid = QFont()
        mid.setPointSize(22)
        mid.setBold(True)

        self.bpm_label = QLabel("---")
        self.bpm_label.setFont(big)
        self.spo2_label = QLabel("--")
        self.spo2_label.setFont(mid)
        self.spo2_label.setStyleSheet("color: #26c6da;")
        self.heart_label = QLabel("♥")
        self.heart_label.setFont(big)
        self.heart_label.setStyleSheet(HEART_OFF)
        self.finger_label = QLabel("指: -")

        grid = QGridLayout(box)
        grid.addWidget(self.bpm_label, 0, 0)
        grid.addWidget(QLabel("BPM"), 1, 0)
        grid.addWidget(self.spo2_label, 0, 1)
        grid.addWidget(QLabel("SpO2 %"), 1, 1)
        grid.addWidget(self.heart_label, 0, 2, alignment=Qt.AlignRight)
        grid.addWidget(self.finger_label, 1, 2, alignment=Qt.AlignRight)

        # 拍動音（ピッ）
        self.beep_check = QCheckBox("拍動音（ピッ）")
        self.beep_check.toggled.connect(self._on_beep_toggled)
        self.beep_volume_slider = QSlider(Qt.Horizontal)
        self.beep_volume_slider.setRange(0, 100)
        self.beep_volume_slider.setToolTip("拍動音の音量")
        self.beep_volume_slider.valueChanged.connect(self._on_beep_volume_changed)
        beep_row = QHBoxLayout()
        beep_row.addWidget(self.beep_check)
        beep_row.addWidget(QLabel("音量"))
        beep_row.addWidget(self.beep_volume_slider, 1)
        beep_test_btn = QPushButton("試聴")
        beep_test_btn.setToolTip("ビープを 1 回だけ鳴らします")
        beep_test_btn.clicked.connect(lambda: self.beeper.play(force=True))
        beep_row.addWidget(beep_test_btn)
        grid.addLayout(beep_row, 2, 0, 1, 3)
        return box

    def _build_connection_group(self) -> QGroupBox:
        box = QGroupBox("接続")
        self.source_combo = QComboBox()
        for label, key in SOURCE_ITEMS:
            self.source_combo.addItem(label, key)
        self.source_combo.currentIndexChanged.connect(self._update_source_rows)

        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(220)
        refresh_btn = QPushButton("更新")
        refresh_btn.clicked.connect(self._refresh_ports)
        port_row = QHBoxLayout()
        port_row.addWidget(self.port_combo, 1)
        port_row.addWidget(refresh_btn)
        self.port_row_widget = QWidget()
        self.port_row_widget.setLayout(port_row)
        port_row.setContentsMargins(0, 0, 0, 0)

        self.baud_combo = QComboBox()
        self.baud_combo.setEditable(True)
        self.baud_combo.addItems(BAUDRATES)

        self.udp_port_spin = QSpinBox()
        self.udp_port_spin.setRange(1, 65535)

        self.connect_btn = QPushButton("接続")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        self.conn_status_label = QLabel("未接続")
        self.fw_label = QLabel("")

        self.conn_form = QFormLayout(box)
        self.conn_form.addRow("入力", self.source_combo)
        self.conn_form.addRow("ポート", self.port_row_widget)
        self.conn_form.addRow("ボーレート", self.baud_combo)
        self.conn_form.addRow("UDP 受信ポート", self.udp_port_spin)
        self.conn_form.addRow(self.connect_btn)
        self.conn_form.addRow("状態", self.conn_status_label)
        self.conn_form.addRow("デバイス", self.fw_label)
        return box

    def _build_values_group(self) -> QGroupBox:
        box = QGroupBox("取得する値")
        grid = QGridLayout(box)
        for col, text in enumerate(("値", "現在値", "グラフ", "OSC", "OSC アドレス")):
            header = QLabel(text)
            header.setStyleSheet("font-weight: bold;")
            grid.addWidget(header, 0, col)

        self.value_labels: dict[str, QLabel] = {}
        self.graph_checks: dict[str, QCheckBox] = {}
        self.osc_checks: dict[str, QCheckBox] = {}
        self.address_edits: dict[str, QLineEdit] = {}
        for row, key in enumerate(VALUE_KEYS, start=1):
            name_label = QLabel(VALUE_LABELS[key])
            if key in ("ir", "red"):
                name_label.setToolTip(RAW_UNIT_TIP)
            grid.addWidget(name_label, row, 0)
            value_label = QLabel("-")
            value_label.setMinimumWidth(60)
            self.value_labels[key] = value_label
            grid.addWidget(value_label, row, 1)

            if key in GRAPH_KEYS:
                gcheck = QCheckBox()
                gcheck.toggled.connect(lambda on, k=key: self._on_graph_check(k, on))
                self.graph_checks[key] = gcheck
                grid.addWidget(gcheck, row, 2, alignment=Qt.AlignCenter)

            ocheck = QCheckBox()
            ocheck.toggled.connect(lambda on, k=key: self._on_osc_check(k, on))
            self.osc_checks[key] = ocheck
            grid.addWidget(ocheck, row, 3, alignment=Qt.AlignCenter)

            edit = QLineEdit()
            edit.setPlaceholderText(DEFAULT_ADDRESSES[key])
            edit.editingFinished.connect(lambda k=key: self._on_address_edited(k))
            self.address_edits[key] = edit
            grid.addWidget(edit, row, 4)
        grid.setColumnStretch(4, 1)
        return box

    def _build_osc_group(self) -> QGroupBox:
        box = QGroupBox("OSC 送信先")
        self.osc_table = QTableWidget(0, 3)
        self.osc_table.setHorizontalHeaderLabels(["有効", "ホスト", "ポート"])
        self.osc_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.osc_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.osc_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.osc_table.setColumnWidth(2, 80)
        self.osc_table.verticalHeader().setVisible(False)
        self.osc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.osc_table.setMaximumHeight(130)
        self.osc_table.itemChanged.connect(self._apply_osc_targets)

        add_btn = QPushButton("追加")
        add_btn.clicked.connect(lambda: self._add_osc_row(OscTarget()))
        remove_btn = QPushButton("削除")
        remove_btn.clicked.connect(self._remove_osc_row)
        test_btn = QPushButton("テスト送信")
        test_btn.setToolTip("/heart/test 1 を全送信先に送ります")
        test_btn.clicked.connect(self._on_osc_test)
        btn_row = QHBoxLayout()
        btn_row.addWidget(add_btn)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(test_btn)

        self.raw_hz_spin = QDoubleSpinBox()
        self.raw_hz_spin.setRange(0, 200)
        self.raw_hz_spin.setDecimals(0)
        self.raw_hz_spin.setSuffix(" Hz")
        self.raw_hz_spin.setSpecialValueText("無制限")
        self.raw_hz_spin.valueChanged.connect(self._on_raw_hz_changed)
        hz_row = QHBoxLayout()
        hz_row.addWidget(QLabel("IR / Red の最大送信レート"))
        hz_row.addWidget(self.raw_hz_spin)
        hz_row.addStretch(1)

        layout = QVBoxLayout(box)
        layout.addWidget(self.osc_table)
        layout.addLayout(btn_row)
        layout.addLayout(hz_row)
        return box

    def _build_record_group(self) -> QGroupBox:
        box = QGroupBox("記録")
        self.rec_btn = QPushButton("● 記録開始")
        self.rec_btn.clicked.connect(self._toggle_record)
        self.rec_status_label = QLabel("停止中")

        self.save_dir_edit = QLineEdit()
        self.save_dir_edit.editingFinished.connect(
            lambda: setattr(self.settings, "save_dir", self.save_dir_edit.text().strip())
        )
        browse_btn = QPushButton("参照…")
        browse_btn.clicked.connect(self._browse_save_dir)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.save_dir_edit, 1)
        dir_row.addWidget(browse_btn)

        open_dir_btn = QPushButton("保存先を開く")
        open_dir_btn.clicked.connect(self._open_save_dir)
        open_csv_btn = QPushButton("記録 CSV を開く…")
        open_csv_btn.clicked.connect(self._open_csv)
        tools_row = QHBoxLayout()
        tools_row.addWidget(open_dir_btn)
        tools_row.addWidget(open_csv_btn)

        self.last_saved_label = QLabel("")
        self.last_saved_label.setWordWrap(True)
        self.last_saved_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        layout = QVBoxLayout(box)
        rec_row = QHBoxLayout()
        rec_row.addWidget(self.rec_btn)
        rec_row.addWidget(self.rec_status_label, 1)
        layout.addLayout(rec_row)
        layout.addWidget(QLabel("保存先フォルダ（記録停止時に CSV を自動保存）"))
        layout.addLayout(dir_row)
        layout.addLayout(tools_row)
        layout.addWidget(self.last_saved_label)
        return box

    def _build_graph_area(self) -> QWidget:
        self.window_combo = QComboBox()
        for sec in GRAPH_WINDOWS:
            self.window_combo.addItem(f"{sec} 秒" if sec < 60 else f"{sec // 60} 分", sec)
        self.window_combo.currentIndexChanged.connect(
            lambda: setattr(self.settings, "graph_window", self.window_combo.currentData())
        )
        self.pause_check = QCheckBox("一時停止")
        self.pause_check.toggled.connect(self._on_pause_toggled)
        autoscale_btn = QPushButton("オートスケール")
        clear_btn = QPushButton("クリア")
        clear_btn.clicked.connect(self._clear_graph)
        png_btn = QPushButton("PNG 保存")
        png_btn.clicked.connect(self._save_png)

        self.graph = GraphWidget(live=True)
        autoscale_btn.clicked.connect(self.graph.auto_scale)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("表示幅"))
        toolbar.addWidget(self.window_combo)
        toolbar.addWidget(self.pause_check)
        toolbar.addStretch(1)
        toolbar.addWidget(autoscale_btn)
        toolbar.addWidget(clear_btn)
        toolbar.addWidget(png_btn)

        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addLayout(toolbar)
        layout.addWidget(self.graph, 1)
        return w

    # ======================================================================
    # 設定 ↔ UI
    # ======================================================================
    def _apply_settings_to_ui(self) -> None:
        s = self.settings
        idx = self.source_combo.findData(s.source)
        self.source_combo.setCurrentIndex(max(idx, 0))
        self._refresh_ports()
        self.baud_combo.setCurrentText(str(s.baudrate))
        self.udp_port_spin.setValue(s.udp_port)
        self._update_source_rows()

        for key in VALUE_KEYS:
            v = s.values[key]
            self.osc_checks[key].setChecked(v.osc)
            self._on_osc_check(key, v.osc)
            if key in self.graph_checks:
                self.graph_checks[key].setChecked(v.graph)
                self._on_graph_check(key, v.graph)
            self.address_edits[key].setText(v.address)
            self._on_address_edited(key)

        self.osc_table.blockSignals(True)
        for tgt in s.osc_targets:
            self._add_osc_row(tgt, apply=False)
        self.osc_table.blockSignals(False)
        self._apply_osc_targets()
        self.raw_hz_spin.setValue(s.osc_raw_max_hz)
        self.osc.raw_max_hz = s.osc_raw_max_hz

        self.beep_check.setChecked(s.beep_enabled)
        self._on_beep_toggled(s.beep_enabled)
        self.beep_volume_slider.setValue(s.beep_volume)
        self._on_beep_volume_changed(s.beep_volume)
        if not self.beeper.available:
            self.beep_check.setEnabled(False)
            self.beep_check.setToolTip("音声出力デバイスを開けなかったため使用できません")

        self.save_dir_edit.setText(s.save_dir)
        widx = self.window_combo.findData(s.graph_window)
        self.window_combo.setCurrentIndex(widx if widx >= 0 else 1)

    def _collect_settings(self) -> None:
        s = self.settings
        s.source = self.source_combo.currentData()
        if self.port_combo.currentData():
            s.serial_port = self.port_combo.currentData()
        try:
            s.baudrate = int(self.baud_combo.currentText())
        except ValueError:
            pass
        s.udp_port = self.udp_port_spin.value()
        s.save_dir = self.save_dir_edit.text().strip()

    def _save_settings(self) -> None:
        self._collect_settings()
        try:
            self.settings.save(self.settings_path)
        except OSError as e:
            log.warning("設定を保存できませんでした: %s", e)

    # ======================================================================
    # 接続
    # ======================================================================
    def _update_source_rows(self) -> None:
        source = self.source_combo.currentData()
        self.conn_form.setRowVisible(self.port_row_widget, source == "serial")
        self.conn_form.setRowVisible(self.baud_combo, source == "serial")
        self.conn_form.setRowVisible(self.udp_port_spin, source == "udp")

    def _refresh_ports(self) -> None:
        current = self.port_combo.currentData() or self.settings.serial_port
        self.port_combo.clear()
        try:
            ports = list_serial_ports()
        except Exception as e:  # noqa: BLE001
            log.warning("シリアルポート一覧を取得できません: %s", e)
            ports = []
        for device, desc in ports:
            self.port_combo.addItem(f"{device} - {desc}" if desc != device else device, device)
        if not ports:
            self.port_combo.addItem("（ポートが見つかりません）", "")
        idx = self.port_combo.findData(current)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)

    def _set_connection_widgets_enabled(self, enabled: bool) -> None:
        for w in (self.source_combo, self.port_row_widget, self.baud_combo, self.udp_port_spin):
            w.setEnabled(enabled)

    def _on_connect_clicked(self) -> None:
        if self.source is not None:
            self._stop_source()
        else:
            self._start_source()

    def _start_source(self) -> None:
        self._collect_settings()
        s = self.settings
        on_msg, on_status = self.bridge.message.emit, self.bridge.status.emit
        if s.source == "serial":
            port = self.port_combo.currentData()
            if not port:
                QMessageBox.warning(self, "接続", "シリアルポートを選択してください。")
                return
            self.source = SerialSource(port, s.baudrate, on_msg, on_status)
        elif s.source == "udp":
            self.source = UdpSource(s.udp_port, on_msg, on_status)
        else:
            self.source = SimulatorSource(on_msg, on_status)
        self.conn_status_label.setText("接続中…")
        self.conn_status_label.setStyleSheet("")
        self.connect_btn.setText("切断")
        self._set_connection_widgets_enabled(False)
        self.source.start()

    def _stop_source(self) -> None:
        if self.source is not None:
            self.source.stop()
            self.source = None
        self.connect_btn.setText("接続")
        self._set_connection_widgets_enabled(True)
        self.conn_status_label.setText("未接続")
        self.conn_status_label.setStyleSheet("")

    def _on_status(self, kind: str, detail: str) -> None:
        if kind == "connected":
            self.conn_status_label.setText(f"接続: {detail}")
            self.conn_status_label.setStyleSheet("color: #2e7d32; font-weight: bold;")
        elif kind == "error":
            self.conn_status_label.setText(f"エラー: {detail}")
            self.conn_status_label.setStyleSheet("color: #c62828; font-weight: bold;")
            self.statusBar().showMessage(f"接続エラー: {detail}", 8000)
        elif kind == "disconnected":
            # 受信スレッドが自ら終了した場合（ケーブル抜け等）。ユーザー操作による切断なら source は既に None。
            if self.source is not None and not self.source.running:
                self.source = None
                self.connect_btn.setText("接続")
                self._set_connection_widgets_enabled(True)
                if not self.conn_status_label.text().startswith("エラー"):
                    self.conn_status_label.setText("切断されました")
                    self.conn_status_label.setStyleSheet("color: #c62828;")

    # ======================================================================
    # 受信データ
    # ======================================================================
    def _on_message(self, msg: Message) -> None:
        self.msg_count += 1
        self.recorder.add(msg)
        self.osc.handle(msg)
        x = msg.pc_time - self.t0

        if msg.type == "raw":
            self.raw_buf.append(x, msg.ir, msg.red)
            self.latest["ir"] = msg.ir
            self.latest["red"] = msg.red
        elif msg.type == "vital":
            finger = bool(msg.finger)
            bpm = msg.bpm if finger and (msg.bpm or 0) > 0 else math.nan
            spo2 = float(msg.spo2) if finger and (msg.spo2 or 0) > 0 else math.nan
            self.vital_buf.append(x, bpm, spo2)
            self.latest["bpm"] = bpm
            self.latest["spo2"] = spo2
            self.latest["finger"] = finger
            self._update_current_values()
        elif msg.type == "beat":
            self.beat_count += 1
            self.value_labels["beat"].setText(str(self.beat_count))
            self.beeper.play()
            self.heart_label.setStyleSheet(HEART_ON)
            QTimer.singleShot(150, lambda: self.heart_label.setStyleSheet(HEART_OFF))
        elif msg.type == "info":
            fw = msg.extra.get("fw", "?")
            mode = msg.extra.get("mode", "?")
            self.fw_label.setText(f"fw {fw} / mode {mode}")

    def _update_current_values(self) -> None:
        bpm = self.latest.get("bpm", math.nan)
        spo2 = self.latest.get("spo2", math.nan)
        finger = self.latest.get("finger", False)
        bpm_text = "---" if math.isnan(bpm) else f"{bpm:.0f}"
        spo2_text = "--" if math.isnan(spo2) else f"{spo2:.0f}"
        self.bpm_label.setText(bpm_text)
        self.spo2_label.setText(spo2_text)
        self.finger_label.setText("指: あり" if finger else "指: なし")
        self.value_labels["bpm"].setText("-" if math.isnan(bpm) else f"{bpm:.1f}")
        self.value_labels["spo2"].setText(spo2_text)
        self.value_labels["finger"].setText("1" if finger else "0")

    def _on_beep_toggled(self, on: bool) -> None:
        self.settings.beep_enabled = on
        self.beeper.enabled = on
        self.beep_volume_slider.setEnabled(on)

    def _on_beep_volume_changed(self, value: int) -> None:
        self.settings.beep_volume = value
        self.beeper.set_volume(value / 100.0)

    # ======================================================================
    # グラフ
    # ======================================================================
    def _on_graph_tick(self) -> None:
        for key in ("ir", "red"):
            if key in self.latest:
                self.value_labels[key].setText(str(self.latest[key]))
        self._update_record_status()

        if self.pause_check.isChecked():
            return
        now = time.time() - self.t0
        t_min = now - self.settings.graph_window
        t, v = self.raw_buf.since(t_min)
        self.graph.set_series("ir", t, v[:, 0])
        self.graph.set_series("red", t, v[:, 1])
        # トレンドは 1 点前から描いて左端を途切れさせない
        t, v = self.vital_buf.since(t_min - 1.5)
        self.graph.set_series("bpm", t, v[:, 0])
        self.graph.set_series("spo2", t, v[:, 1])
        self.graph.set_x_range(t_min, now)

    def _on_pause_toggled(self, paused: bool) -> None:
        for plot in self.graph.plots.values():
            plot.setMouseEnabled(x=paused, y=True)

    def _on_graph_check(self, key: str, on: bool) -> None:
        self.settings.values[key].graph = on
        self.graph.set_plot_visible(key, on)

    def _clear_graph(self) -> None:
        self.raw_buf.clear()
        self.vital_buf.clear()
        self.graph.clear_data()

    def _save_png(self) -> None:
        default = Path(self.settings.save_dir) / f"heartrate_graph_{datetime.now():%Y%m%d_%H%M%S}.png"
        path, _ = QFileDialog.getSaveFileName(self, "グラフを PNG で保存", str(default), "PNG (*.png)")
        if not path:
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if self.graph.grab().save(path):
            self.statusBar().showMessage(f"保存しました: {path}", 5000)
        else:
            QMessageBox.warning(self, "保存失敗", f"保存できませんでした: {path}")

    # ======================================================================
    # OSC
    # ======================================================================
    def _on_osc_check(self, key: str, on: bool) -> None:
        self.settings.values[key].osc = on
        self.osc.enabled[key] = on

    def _on_address_edited(self, key: str) -> None:
        edit = self.address_edits[key]
        text = edit.text().strip() or DEFAULT_ADDRESSES[key]
        if not text.startswith("/"):
            text = "/" + text
        if edit.text() != text:
            edit.setText(text)
        self.settings.values[key].address = text
        self.osc.addresses[key] = text

    def _add_osc_row(self, target: OscTarget, apply: bool = True) -> None:
        self.osc_table.blockSignals(True)
        row = self.osc_table.rowCount()
        self.osc_table.insertRow(row)
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        check.setCheckState(Qt.Checked if target.enabled else Qt.Unchecked)
        self.osc_table.setItem(row, 0, check)
        self.osc_table.setItem(row, 1, QTableWidgetItem(target.host))
        self.osc_table.setItem(row, 2, QTableWidgetItem(str(target.port)))
        self.osc_table.blockSignals(False)
        if apply:
            self._apply_osc_targets()

    def _remove_osc_row(self) -> None:
        rows = sorted({i.row() for i in self.osc_table.selectedIndexes()}, reverse=True)
        if not rows and self.osc_table.rowCount():
            rows = [self.osc_table.rowCount() - 1]
        for row in rows:
            self.osc_table.removeRow(row)
        self._apply_osc_targets()

    def _apply_osc_targets(self, *_args) -> None:
        targets: list[OscTarget] = []
        for row in range(self.osc_table.rowCount()):
            enabled_item = self.osc_table.item(row, 0)
            host_item = self.osc_table.item(row, 1)
            port_item = self.osc_table.item(row, 2)
            host = host_item.text().strip() if host_item else ""
            try:
                port = int(port_item.text()) if port_item else 0
                valid = 0 < port < 65536
            except ValueError:
                port, valid = 0, False
            if port_item is not None:
                # 不正なポートは赤字（正常時はテーマ既定色に戻す）
                port_item.setData(Qt.ForegroundRole, None if valid else QColor("#e53935"))
            targets.append(
                OscTarget(
                    host=host,
                    port=port if valid else 9000,
                    enabled=bool(enabled_item and enabled_item.checkState() == Qt.Checked and valid),
                )
            )
        self.settings.osc_targets = targets
        self.osc.set_targets(targets)

    def _on_raw_hz_changed(self, value: float) -> None:
        self.settings.osc_raw_max_hz = value
        self.osc.raw_max_hz = value

    def _on_osc_test(self) -> None:
        if self.osc.target_count == 0:
            QMessageBox.information(self, "OSC", "有効な送信先がありません。")
            return
        self.osc.send_test()
        self.statusBar().showMessage(f"テスト送信しました（{self.osc.target_count} 送信先）", 3000)

    # ======================================================================
    # 記録
    # ======================================================================
    def _toggle_record(self) -> None:
        if not self.recorder.recording:
            self.recorder.start()
            self.rec_btn.setText("■ 記録停止")
            self.rec_btn.setStyleSheet("color: white; background: #c62828; font-weight: bold;")
        else:
            self._stop_and_save_record()

    def _stop_and_save_record(self) -> None:
        self.recorder.stop()
        self.rec_btn.setText("● 記録開始")
        self.rec_btn.setStyleSheet("")
        started = datetime.fromtimestamp(self.recorder.started_at or time.time())
        save_dir = Path(self.save_dir_edit.text().strip() or self.settings.save_dir)
        path = save_dir / default_filename(started)
        try:
            self.recorder.save_csv(path)
        except OSError as e:
            QMessageBox.critical(self, "保存失敗", f"CSV を保存できませんでした:\n{path}\n{e}")
            return
        self.last_saved_label.setText(f"保存: {path}")
        self.statusBar().showMessage(f"記録を保存しました: {path}", 8000)

    def _update_record_status(self) -> None:
        if self.recorder.started_at is None:
            return
        elapsed = int(self.recorder.elapsed)
        state = "記録中" if self.recorder.recording else "停止"
        self.rec_status_label.setText(
            f"{state}  {elapsed // 60:02d}:{elapsed % 60:02d}  /  {self.recorder.sample_count} サンプル"
        )

    def _browse_save_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "保存先フォルダ", self.save_dir_edit.text())
        if path:
            self.save_dir_edit.setText(path)
            self.settings.save_dir = path

    def _open_save_dir(self) -> None:
        path = Path(self.save_dir_edit.text().strip() or self.settings.save_dir)
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "記録 CSV を開く", self.save_dir_edit.text(), "CSV (*.csv)")
        if not path:
            return
        try:
            win = ReviewWindow(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "読込失敗", f"CSV を読み込めませんでした:\n{path}\n{e}")
            return
        self._review_windows = [w for w in self._review_windows if w.isVisible()]
        self._review_windows.append(win)
        win.show()

    # ======================================================================
    # ステータス・終了
    # ======================================================================
    def _on_status_tick(self) -> None:
        rate = self.msg_count - self._last_msg_count
        self._last_msg_count = self.msg_count
        invalid = self.source.invalid_lines if self.source else 0
        text = (
            f"受信 {rate} msg/s　|　OSC 送信 {self.osc.sent_count}（送信先 {self.osc.target_count}）"
            f"　|　OSC エラー {self.osc.error_count}　|　不正行 {invalid}"
        )
        if self.osc.last_error:
            text += f"　|　最後のエラー: {self.osc.last_error}"
        self.status_label.setText(text)

    def start_simulator(self) -> None:
        """--simulate 起動用。"""
        self.source_combo.setCurrentIndex(self.source_combo.findData("simulator"))
        self._start_source()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.recorder.recording:
            self._stop_and_save_record()
        if self.source is not None:
            self._stop_source()
        self._save_settings()
        self.beeper.close()
        for w in self._review_windows:
            w.close()
        super().closeEvent(event)
