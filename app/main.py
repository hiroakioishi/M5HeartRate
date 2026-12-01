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
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from m5heartrate.ui.main_window import MainWindow

FROZEN = getattr(sys, "frozen", False)  # PyInstaller でビルドした exe として実行中
# exe の場合は exe と同じフォルダ、スクリプトの場合は app/ に設定・ログを置く
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
DEFAULT_SETTINGS = APP_DIR / "settings.json"
# 同梱リソース（アイコン等）。exe では PyInstaller の展開先（sys._MEIPASS）にある
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ICON_PATH = RESOURCE_DIR / "assets" / "icon.png"


def _set_windows_app_id() -> None:
    """python.exe から起動した場合もタスクバーにアプリのアイコンを出すため、AppUserModelID を設定する。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("M5HeartRate.App")
    except (AttributeError, OSError):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="M5HeartRate 受信・可視化・OSC 転送アプリ")
    parser.add_argument("--simulate", action="store_true", help="シミュレーターで受信を開始する")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS, help="設定ファイルのパス")
    parser.add_argument("-v", "--verbose", action="store_true", help="デバッグログを表示")
    args = parser.parse_args()

    log_kwargs: dict = {
        "level": logging.DEBUG if args.verbose else logging.INFO,
        "format": "%(asctime)s %(levelname)s %(name)s: %(message)s",
    }
    if sys.stderr is None:
        # ウィンドウ版 exe にはコンソールが無いので、ログは exe の横のファイルへ
        log_kwargs["filename"] = str(APP_DIR / "M5HeartRate.log")
        log_kwargs["encoding"] = "utf-8"
    logging.basicConfig(**log_kwargs)
    pg.setConfigOptions(antialias=False)

    _set_windows_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName("M5HeartRate")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    else:
        logging.warning("アイコンが見つかりません: %s", ICON_PATH)
    window = MainWindow(args.settings)
    window.show()
    if args.simulate:
        window.start_simulator()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
