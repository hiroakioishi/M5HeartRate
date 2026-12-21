<p align="center">
  <img src="app/assets/icon.png" width="128" alt="M5HeartRate icon">
</p>

# M5HeartRate

M5Stack Core2 と MAX30100（心拍・SpO2 センサー）で心拍を計測し、PC の GUI アプリで
**グラフ表示・記録・OSC 送信**を行うシステムです。
OSC で TouchDesigner / Max / Ableton Live（Max for Live）/ Unity / Processing などに心拍をリアルタイムで送れます。

```
[MAX30100] --I2C--> [M5Stack Core2] --USB Serial / Wi-Fi UDP--> [PC アプリ] --OSC--> [他のアプリ]
```

![スクリーンショット](docs/screenshot.png)

## 主な機能

**M5Stack Core2（ファームウェア）**
- 心拍数（BPM）、SpO2、生データ（IR / Red）、拍動イベントを取得
- LCD に BPM・SpO2・拍動インジケーターと、ボタン C で切り替えられる 9 種類のグラフ（脈波・トレンド・拍動間隔・心拍変動など）を表示
- USB シリアル または Wi-Fi（UDP）で PC へ送信

**PC アプリ（Python / Windows 用 exe あり）**
- 入力: USB シリアル / Wi-Fi UDP / シミュレーター（機材なしで試せるダミーデータ）
- 値ごとに「グラフ表示」「OSC 送信」を選択、OSC アドレスも変更可能
- OSC 送信先を複数登録
- IR / Red / 心拍数 / SpO2 のリアルタイムグラフ（心拍数・SpO2 は各点に数値を表示）
- 拍動に合わせて「ピッ」と鳴らす（ON/OFF・音量）
- 記録して CSV に保存、保存した CSV をグラフで見返す、グラフの PNG 保存
- 設定は次回起動時に復元

## 必要なもの

| 種類 | 内容 |
|---|---|
| マイコン | M5Stack Core2 |
| センサー | MAX30100 モジュール |
| PC | Windows 10 / 11（Python 版は macOS でも動作する見込み。未確認） |
| ファームウェア開発 | [PlatformIO](https://platformio.org/)（VS Code 拡張または CLI） |
| PC アプリ（ソースから動かす場合） | Python 3.11 以上 |

## 1. 配線

MAX30100 を Core2 の **Grove Port A**（赤いポート）につなぎます。

| MAX30100 | M5Stack Core2 |
|---|---|
| VIN | 3.3V（Port A の電源は 5V なので、モジュールにレギュレータがあるか確認） |
| GND | GND |
| SDA | G32（Port A） |
| SCL | G33（Port A） |
| INT | 未使用 |

> **注意:** 安価な紫色の MAX30100 モジュールは I2C のプルアップ抵抗が 1.8V につながっていて、
> 読み取れないことがあります。その場合は抵抗を改造するか、3.3V へ 4.7kΩ で外部プルアップしてください。

## 2. ファームウェアの書き込み

```powershell
cd firmware
pio run -t upload
```

シリアルモニタで JSON の行が流れていれば動作しています。

```powershell
cd firmware
pio device monitor -b 115200
```

### Wi-Fi（UDP）で送る場合

`firmware/include/secrets.example.h` を `secrets.h` という名前でコピーし、SSID・パスワード・送信先 PC の IP アドレスを書き換えてから書き込みます。
`secrets.h` は Git の管理対象外です。`secrets.h` が無い場合、Wi-Fi モードは無効になります。

### 画面の向き

初期設定では、画面は縦向きです（`DISPLAY_ROTATION = 0`）。本体のタッチボタン A/B/C は画面の右側に来て、ボタンの役割（MODE / TX / VIEW）は画面の右端に上から順に表示されます。
向きは `firmware/src/main.cpp` の `DISPLAY_ROTATION` で変えられます（`0` = 縦向き・ボタンが右、`1` = 横向き・ボタンが下、`2` = 縦向き・ボタンが左（`0` の 180° 回転）、`3` = 横向き上下反転）。画面のレイアウトは向きに合わせて自動で切り替わります。

### M5Stack のボタン

| ボタン | 動作 |
|---|---|
| A | 送信モード切替（USB シリアル / Wi-Fi UDP） |
| B | 送信 ON / OFF |
| C（短く押す） | グラフの表示切替（下記） |
| C（長押し 約 1 秒） | IR LED の電流（感度）切替 |

### M5Stack のグラフ表示

ボタン C を短く押すと、画面下部のグラフが次の順に切り替わります。左上に表示名（例: `4/9 HR trend`）が出ます。最後に見ていた表示は電源を切っても覚えています。

| # | 表示 | 内容 |
|---|---|---|
| 1 | Pulse | IR の脈波（緑）。拍動を検出した位置に暗い赤の縦線 |
| 2 | IR + Red | IR（水色）と Red（赤）の脈波を重ねて表示 |
| 3 | Raw IR / Red | IR / Red の生データ（上下 2 段、現在値つき） |
| 4 | HR trend | 心拍数の推移（1 秒ごと、最大約 5 分） |
| 5 | SpO2 trend | SpO2 の推移（1 秒ごと、最大約 5 分） |
| 6 | IBI | 拍動間隔 [ms]。1 拍 = 1 本の棒（タコグラム）。最新は白 |
| 7 | HRV (RMSSD) | 心拍変動（直近 30 拍の RMSSD）の推移と現在値。10 拍ほどたまるまでは「Collecting」 |
| 8 | Poincare | 横: 1 つ前の拍動間隔、縦: 今の拍動間隔 の散布図（直近 100 拍、最新は白） |
| 9 | Signal | IR / Red の明るさ（指の接触。白線は指検出のしきい値）と灌流指標（PI） |

拍動間隔・心拍変動は 10ms 刻みで、体の動きや指の押し付け具合で乱れやすいため目安として見てください。

指をセンサーに軽く乗せると計測が始まります。強く押しつけると脈が取れにくくなります。

## 3. PC アプリ

### exe で使う（Windows）

[Releases](https://github.com/hiroakioishi/M5HeartRate/releases) から `M5HeartRate.exe` をダウンロードし、ダブルクリックで起動します（1 ファイル形式のため、起動に数秒かかります）。
署名していないため、初回起動時に Windows SmartScreen の警告が出ることがあります（「詳細情報」→「実行」で起動できます）。
設定ファイル `settings.json` とログは exe と同じフォルダに作られるので、書き込みできるフォルダに置いてください。

### ソースから動かす

```powershell
cd app
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

機材が無くても、シミュレーターで動作を試せます。

```powershell
cd app
.\.venv\Scripts\python main.py --simulate
```

### exe をビルドする

```powershell
cd app
.\build.ps1
```

`app/dist/M5HeartRate.exe` ができます。

### 使い方

1. **接続**: 「入力」で USB Serial / Wi-Fi UDP / シミュレーターを選び、「接続」を押します。
   - USB Serial: M5Stack の COM ポートを選択（一覧に無ければ「更新」）。ボーレートは 115200。
   - Wi-Fi UDP: 受信ポート（初期値 12000）を `secrets.h` の `UDP_TARGET_PORT` と合わせます。
2. **取得する値**: 値ごとに「グラフ」「OSC」のチェックで、グラフ表示と OSC 送信を選びます。OSC アドレスも変更できます。
3. **OSC 送信先**: 送り先のホストとポートを登録します（複数可）。「テスト送信」で `/heart/test 1` を送れます。
4. **記録**: 「● 記録開始」で記録を始め、「■ 記録停止」で保存先フォルダに CSV が自動保存されます。
   「記録 CSV を開く…」で保存した記録をグラフで見返せます。
5. **拍動音**: 「拍動音（ピッ）」で ON/OFF、スライダーで音量、「試聴」で 1 回鳴らせます。

## OSC

| アドレス | 型 | 内容 | 送信タイミング |
|---|---|---|---|
| `/heart/bpm` | float | 心拍数 [BPM] | 約 1 秒ごと |
| `/heart/spo2` | int | SpO2 [%] | 約 1 秒ごと |
| `/heart/finger` | int | 指検出（1 / 0） | 約 1 秒ごと |
| `/heart/beat` | int | 拍動（常に 1） | 拍動を検出したとき |
| `/heart/ir` | int | IR 生データ [counts] | 最大 50 回/秒（変更可） |
| `/heart/red` | int | Red 生データ [counts] | 最大 50 回/秒（変更可） |
| `/heart/test` | int | テスト送信（1） | 「テスト送信」ボタン |

- 初期の送信先は `127.0.0.1:9000` です。
- IR / Red は MAX30100 の AD 変換値で、物理単位はありません。
- 指がセンサーに乗っていないときは BPM・SpO2 が 0 になり、拍動は送られません。
- 1 つの UDP ポートを受信できるアプリは 1 つだけです。複数のアプリに送るときは、送信先を追加してポートを分けてください。

### 例: Ableton Live でドラムを鳴らす（Max for Live）

Live 本体は OSC を受信できないため、Max for Live の **Max MIDI Effect** を使います。
MIDI トラックの Drum Rack の前にデバイスを置き、次のようにつなぎます（Max for Live では `noteout` が使えないので `midiformat` → `midiout` を使います）。

```
[udpreceive 9000]
 |
[route /heart/beat]
 |
[t b]
 |
[i 36]                ← 鳴らしたいパッドのノート番号（36 = C1 = 左下のパッド。多くのキットでキック）
 |
[makenote 100 100]
 |        |
[pack i i]
 |
[midiformat]
 |
[midiout]  ←─ [midiin]   （クリップの MIDI もそのまま通す）
```

ノート番号は「(オクターブ + 2) × 12 + 音名の値」で求められます（Live では C3 = 60。例: C1 = 36、D1 = 38、F#1 = 42）。

## M5 → PC の通信フォーマット

1 行 1 メッセージの JSON（JSON Lines）です。USB シリアル（115200bps）と UDP で共通です。

```json
{"t":123456,"type":"raw","ir":51234,"red":40321}
{"t":123500,"type":"vital","bpm":72.4,"spo2":97,"finger":1}
{"t":123510,"type":"beat"}
{"t":0,"type":"info","fw":"0.1.0","mode":"serial"}
```

`t` は M5Stack 起動からの経過ミリ秒です。詳細は [notes/仕様.md](notes/仕様.md) を参照してください。

## 記録 CSV の形式

ファイル名は `heartrate_YYYYMMDD_HHMMSS.csv` です。

| 列 | 内容 |
|---|---|
| `pc_time` | PC で受信した時刻（ISO 8601、ミリ秒まで） |
| `m5_t` | M5Stack の経過ミリ秒 |
| `type` | `raw` / `vital` / `beat` |
| `bpm`, `spo2`, `finger` | `vital` の行のみ |
| `ir`, `red` | `raw` の行のみ |

グラフ・OSC の選択に関係なく、すべての値を記録します。

## トラブルシューティング

| 症状 | 確認すること |
|---|---|
| M5 の画面に「MAX30100 not found」 | 配線（Port A、SDA = G32 / SCL = G33）、モジュールのプルアップ電圧（上記の注意） |
| 「Place your finger」のまま | 指の置き方（軽く乗せる）、ボタン C の長押しで LED 電流を上げる（グラフ 9「Signal」で IR の明るさとしきい値を確認できます）。指検出のしきい値（`FINGER_IR_THRESHOLD`）は実機に合わせて調整が必要な場合があります |
| PC アプリに COM ポートが出ない | USB ケーブル（充電専用ケーブルでないか）、ドライバ、「更新」ボタン |
| 「不正行」が増える | ボーレート（115200）が合っているか |
| OSC が届かない | 送信先のポート、受信側アプリでポートが重複していないか、ファイアウォール |
| 拍動音が鳴らない | 「拍動音（ピッ）」のチェック、「試聴」ボタン、Windows の既定の出力デバイス |

## ディレクトリ構成

```
M5HeartRate/
├── firmware/            # M5Stack Core2 ファームウェア（PlatformIO / Arduino）
├── app/                 # PC アプリ（Python / PySide6 / pyqtgraph）
│   ├── main.py
│   ├── m5heartrate/     # 受信・OSC・記録・GUI
│   ├── tests/           # pytest
│   ├── assets/          # アイコン
│   ├── tools/           # アイコン生成スクリプト
│   └── build.ps1        # exe ビルド
├── notes/               # 仕様書・進捗
└── docs/                # README 用画像
```

## 開発

```powershell
cd app
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
```

## 開発について

このプロジェクト（ファームウェア・PC アプリ・ドキュメント・アイコン）は、[Claude Code](https://claude.com/claude-code)（Anthropic の AI コーディングツール）を使って作成しました。

## 注意

このプロジェクトは趣味・制作用です。医療機器ではないため、計測値を診断や健康管理の判断に使わないでください。

## ライセンス

[MIT License](LICENSE)

使用しているライブラリ（M5Unified、MAX30100lib、PySide6、pyqtgraph、python-osc、pyserial、sounddevice など）は、それぞれのライセンスに従います。
exe には PySide6（Qt、LGPL v3）が含まれるため、exe を配布する場合は Qt / PySide6 のライセンス条件も確認してください。
