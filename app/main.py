"""M5HeartRate PC アプリ 起動スクリプト。

    python main.py              # 通常起動
    python main.py --simulate   # シミュレーターで即座に受信開始（ハードウェアなしの動作確認）
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtWidgets import QApplication

from m5heartrate.ui.main_window import MainWindow

DEFAULT_SETTINGS = Path(__file__).resolve().parent / "settings.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="M5HeartRate 受信・可視化・OSC 転送アプリ")
    parser.add_argument("--simulate", action="store_true", help="シミュレーターで受信を開始する")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS, help="設定ファイルのパス")
    parser.add_argument("-v", "--verbose", action="store_true", help="デバッグログを表示")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    pg.setConfigOptions(antialias=False)

    app = QApplication(sys.argv)
    app.setApplicationName("M5HeartRate")
    window = MainWindow(args.settings)
    window.show()
    if args.simulate:
        window.start_simulator()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
