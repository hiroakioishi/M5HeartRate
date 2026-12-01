# CLAUDE.md

このファイルは、このリポジトリで作業する Claude Code 向けのガイドです。

## プロジェクト概要

M5Stack Core2 と MAX30100（心拍・SpO2 センサー）で心拍データを取得し、PC 上の Python GUI アプリで受信・可視化・記録し、OSC で他アプリ（TouchDesigner / Max / Unity / Processing など）へ転送するシステム。

```
[MAX30100] --I2C--> [M5Stack Core2] --USB Serial / Wi-Fi UDP--> [Python GUI アプリ] --OSC--> [他アプリ]
```

- 詳細仕様: [notes/仕様.md](notes/仕様.md)
- 進捗・TODO: [notes/進捗.md](notes/進捗.md)

## ディレクトリ構成（予定）

```
M5HeartRate/
├── CLAUDE.md
├── notes/
│   ├── 仕様.md          # 仕様書（要件・通信プロトコル・OSCアドレス）
│   └── 進捗.md          # 進捗・TODO・決定事項ログ
├── firmware/            # M5Stack Core2 ファームウェア（PlatformIO / Arduino）
│   ├── platformio.ini
│   └── src/main.cpp
└── app/                 # Python GUI アプリ
    ├── pyproject.toml / requirements.txt
    ├── main.py
    └── m5heartrate/
        ├── receiver/    # Serial / UDP 受信
        ├── protocol.py  # 受信データのパース
        ├── osc_sender.py
        ├── recorder.py  # 記録・CSV保存
        ├── settings.py  # 設定の保存・読込
        └── ui/          # GUI（ウィンドウ・グラフ）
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

## コマンド

```powershell
# ファームウェア ビルド & 書き込み
cd firmware; pio run -t upload
# シリアルモニタ
cd firmware; pio device monitor -b 115200

# Python アプリ セットアップ & 起動
cd app; python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt
cd app; python main.py
```

（実装後、実際のコマンドに合わせて更新すること）

## 開発ルール

- ドキュメント・コメント・コミットメッセージは日本語で書く。コード内の識別子は英語。
- M5 → PC の通信フォーマットと OSC アドレスは [notes/仕様.md](notes/仕様.md) を正とする。変更時は仕様書を先に更新し、ファームウェアと Python 側を同時に合わせる。
- 作業の区切りごとに [notes/進捗.md](notes/進捗.md) を更新する（完了項目・決定事項・課題）。
- GUI スレッドをブロックしない: 受信は別スレッド（QThread 等）で行い、Signal で GUI に渡す。
- 受信・OSC 送信・記録は GUI から独立したモジュールにし、GUI なしでもテストできるようにする。
- ハードウェアが無い環境でも開発できるよう、Python 側にダミーデータ送信モード（シミュレーター）を用意する。
