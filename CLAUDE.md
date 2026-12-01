# CLAUDE.md

このファイルは、このリポジトリで作業する Claude Code 向けのガイドです。

## プロジェクト概要

M5Stack Core2 と MAX30100（心拍・SpO2 センサー）で心拍データを取得し、PC 上の Python GUI アプリで受信・可視化・記録し、OSC で他アプリ（TouchDesigner / Max / Unity / Processing など）へ転送するシステム。

```
[MAX30100] --I2C--> [M5Stack Core2] --USB Serial / Wi-Fi UDP--> [Python GUI アプリ] --OSC--> [他アプリ]
```

- 詳細仕様: [notes/仕様.md](notes/仕様.md)
- 進捗・TODO: [notes/進捗.md](notes/進捗.md)

## ディレクトリ構成

```
M5HeartRate/
├── CLAUDE.md
├── notes/
│   ├── 仕様.md          # 仕様書（要件・通信プロトコル・OSCアドレス）
│   └── 進捗.md          # 進捗・TODO・決定事項ログ
├── firmware/            # M5Stack Core2 ファームウェア（PlatformIO / Arduino）
│   ├── platformio.ini
│   ├── include/secrets.example.h  # Wi-Fi 設定の雛形（secrets.h にコピー、Git 管理外）
│   └── src/main.cpp
└── app/                 # Python GUI アプリ
    ├── requirements.txt / requirements-dev.txt
    ├── main.py          # 起動スクリプト（--simulate でシミュレーター起動）
    ├── M5HeartRate.spec / build.ps1  # PyInstaller で exe ビルド
    ├── assets/          # icon.png / icon.ico（tools/make_icon.py で生成）
    ├── tools/make_icon.py  # アイコン生成（offscreen では文字が□になるので通常環境で実行）
    ├── m5heartrate/
    │   ├── protocol.py  # JSON Lines のパース（Message）
    │   ├── sources.py   # 入力ソース: Serial / UDP / シミュレーター（別スレッド）
    │   ├── osc_sender.py
    │   ├── recorder.py  # 記録・CSV 保存/読込
    │   ├── settings.py  # settings.json の保存・読込
    │   ├── buffer.py    # グラフ用リングバッファ
    │   ├── beeper.py    # 拍動音（ピッ）
    │   └── ui/          # main_window / graph_widget / review_window
    └── tests/           # pytest（GUI 以外）
```

## 技術スタック

### ファームウェア
- PlatformIO（Arduino フレームワーク）、ボード: `m5stack-core2`
- ライブラリ: `M5Unified`、`oxullo/MAX30100lib`
- MAX30100 は Grove Port A（I2C: SDA=G32, SCL=G33）に接続、I2C アドレス `0x57`

### PC アプリ
- Python 3.11+
- GUI: PySide6、グラフ: pyqtgraph
- 通信: pyserial（USB Serial）、socket（UDP）、python-osc（OSC 送信）
- 音: sounddevice（拍動音。出力ストリームを常時開いてノイズを防ぐ）

## コマンド

```powershell
# ファームウェア ビルド & 書き込み
cd firmware; pio run -t upload
# シリアルモニタ
cd firmware; pio device monitor -b 115200

# Python アプリ セットアップ（初回のみ）
cd app; python -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements-dev.txt
# 起動（--simulate: ハードウェアなしでダミーデータを受信）
cd app; .\.venv\Scripts\python main.py
cd app; .\.venv\Scripts\python main.py --simulate
# テスト
cd app; .\.venv\Scripts\python -m pytest -q
# exe ビルド（出力: app\dist\M5HeartRate.exe、1 ファイル・コンソールなし）
cd app; .\build.ps1
```

- `build.ps1` は ASCII のみで書く（Windows PowerShell 5.1 は BOM なしスクリプトを ANSI として読むため）。
- exe 実行時は `settings.json` とログ `M5HeartRate.log` を exe と同じフォルダに置く（`main.py` の `APP_DIR`）。

GUI の動作確認は、`QT_QPA_PLATFORM=offscreen` でシミュレーターを動かし `widget.grab().save()` でスクリーンショットを撮る方法が使える。

## 開発ルール

- ドキュメント・コメント・コミットメッセージは日本語で書く。コード内の識別子は英語。
- M5 → PC の通信フォーマットと OSC アドレスは [notes/仕様.md](notes/仕様.md) を正とする。変更時は仕様書を先に更新し、ファームウェアと Python 側を同時に合わせる。
- 作業の区切りごとに [notes/進捗.md](notes/進捗.md) を更新する（完了項目・決定事項・課題）。
- GUI スレッドをブロックしない: 受信は別スレッド（QThread 等）で行い、Signal で GUI に渡す。
- 受信・OSC 送信・記録は GUI から独立したモジュールにし、GUI なしでもテストできるようにする。
- ハードウェアが無い環境でも開発できるよう、Python 側にダミーデータ送信モード（シミュレーター）を用意する。
