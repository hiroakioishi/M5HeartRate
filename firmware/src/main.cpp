// M5HeartRate ファームウェア
// M5Stack Core2 + MAX30100 で心拍・SpO2・生データを取得し、JSON Lines で PC へ送信する。
// 通信プロトコルは notes/仕様.md §5 を参照。
//
// MAX30100lib の PulseOximeter クラスは生データ（IR/Red）を外部に出さないため、
// 同ライブラリの MAX30100 / フィルタ / BeatDetector / SpO2Calculator を直接組み合わせて
// PulseOximeter と同等の処理を行い、生データも取得できるようにしている。

#include <M5Unified.h>
#include <Preferences.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include "history.h"

#include <MAX30100.h>
#include <MAX30100_BeatDetector.h>
#include <MAX30100_Filters.h>
#include <MAX30100_SpO2Calculator.h>

#if __has_include("secrets.h")
#include "secrets.h"
#define HAS_WIFI_CONFIG 1
#else
#define HAS_WIFI_CONFIG 0
#endif

// ---------------------------------------------------------------------------
// 設定
// ---------------------------------------------------------------------------
static constexpr const char* FW_VERSION = "0.1.0";

static constexpr int PORT_A_SDA = 32;  // Core2 Grove Port A
static constexpr int PORT_A_SCL = 33;

static constexpr uint32_t SERIAL_BAUD = 115200;

static constexpr uint8_t RAW_DECIMATION = 2;           // 100Hz → 50Hz で raw を送信
static constexpr uint32_t VITAL_INTERVAL_MS = 1000;    // vital 送信間隔
static constexpr float FINGER_IR_THRESHOLD = 20000.0f; // IR 平均がこれ以上なら指あり（要キャリブレーション）
static constexpr float DC_REMOVER_ALPHA = 0.95f;       // PulseOximeter と同じ値

// 画面の向き（M5GFX の setRotation 値）。
//   0 = 縦向き（タッチボタン A/B/C が画面の右側、上から A/B/C）← 現在の既定（2 から 180° 回転）
//   1 = 横向き（ボタンが画面の下）← 初期の既定
//   2 = 縦向き（ボタンが画面の左側、下から A/B/C）
//   3 = 横向き上下反転（ボタンが上）
// 画面レイアウトとボタン名の表示位置は、この値に合わせて自動で切り替わる。
static constexpr uint8_t DISPLAY_ROTATION = 0;

static constexpr uint32_t INFO_REDRAW_MS = 200;
static constexpr uint32_t WAVE_REDRAW_MS = 40;
static constexpr uint32_t SENSOR_RETRY_MS = 1000;

static constexpr uint32_t SAMPLE_PERIOD_MS = 10;  // MAX30100 のサンプリング 100Hz
static constexpr uint32_t IBI_MIN_MS = 300;       // 拍動間隔として受け付ける範囲（200〜30 BPM）
static constexpr uint32_t IBI_MAX_MS = 2000;
static constexpr int RMSSD_WINDOW = 30;           // RMSSD に使う直近の IBI 数
static constexpr int RMSSD_MIN_PAIRS = 9;         // これ未満の組数では RMSSD を出さない（計測中）
static constexpr uint32_t BTN_C_HOLD_MS = 1000;   // BtnC 長押し（LED 電流切替）の判定時間

// BtnC 長押しで切り替える IR LED 電流（感度）
static const LEDCurrent IR_CURRENTS[] = {
    MAX30100_LED_CURR_7_6MA,  MAX30100_LED_CURR_11MA,   MAX30100_LED_CURR_14_2MA,
    MAX30100_LED_CURR_17_4MA, MAX30100_LED_CURR_20_8MA, MAX30100_LED_CURR_27_1MA,
    MAX30100_LED_CURR_37MA,   MAX30100_LED_CURR_50MA,
};
static const char* IR_CURRENT_LABELS[] = {"7.6", "11", "14.2", "17.4", "20.8", "27.1", "37", "50"};
static constexpr size_t IR_CURRENT_COUNT = sizeof(IR_CURRENTS) / sizeof(IR_CURRENTS[0]);
static constexpr LEDCurrent RED_CURRENT = MAX30100_LED_CURR_27_1MA;

// ---------------------------------------------------------------------------
// 状態
// ---------------------------------------------------------------------------
enum class TxMode { Serial, Udp };

static MAX30100 sensor;
static DCRemover irDC(DC_REMOVER_ALPHA);
static DCRemover redDC(DC_REMOVER_ALPHA);
static FilterBuLp1 pulseLpf;
static FilterBuLp1 redPulseLpf;  // Red の脈波（表示用）
static BeatDetector beatDetector;
static SpO2Calculator spo2Calc;

static bool sensorReady = false;
static uint32_t lastSensorRetry = 0;

static TxMode txMode = TxMode::Serial;
static bool txEnabled = true;
static size_t irCurrentIndex = IR_CURRENT_COUNT - 1;  // 既定 50mA（PulseOximeter の既定と同じ）

static float irAvg = 0.0f;
static float redAvg = 0.0f;
static bool fingerOn = false;
static float bpm = 0.0f;
static uint8_t spo2 = 0;
static bool detecting = false;
static uint8_t rawCounter = 0;
static uint32_t lastVitalSent = 0;
static uint32_t lastBeatAt = 0;

static uint32_t sampleCount = 0;      // 100Hz のサンプル数（IBI を描画の遅れに左右されず測るため）
static uint32_t lastBeatSample = 0;
static bool hasLastBeat = false;
static bool pendingBeatMark = false;  // 間引きで捨てるサンプルで拍動を検出した場合、次の表示サンプルに印を付ける
static float currentRmssd = 0.0f;
static int rmssdPairs = 0;

static WiFiUDP udp;
static Preferences prefs;

// 表示用の履歴（50Hz の波形は画面幅の最大 320px ぶん）
static constexpr int WAVE_LEN = 320;
static RingBuffer<float, WAVE_LEN> pulseIrHist;     // IR の脈波（フィルタ後）
static RingBuffer<float, WAVE_LEN> pulseRedHist;    // Red の脈波（フィルタ後）
static RingBuffer<uint16_t, WAVE_LEN> rawIrHist;    // IR 生データ
static RingBuffer<uint16_t, WAVE_LEN> rawRedHist;   // Red 生データ
static RingBuffer<uint8_t, WAVE_LEN> beatMarkHist;  // 拍動を検出したサンプルに 1
static RingBuffer<float, 320> bpmHist;              // 1 秒ごとの BPM（0 = 指なし）
static RingBuffer<uint8_t, 320> spo2Hist;           // 1 秒ごとの SpO2（0 = 指なし）
static RingBuffer<uint16_t, 160> ibiHist;           // 拍動間隔 [ms]（0 = 途切れ）
static RingBuffer<float, 160> rmssdHist;            // 拍動ごとの RMSSD [ms]

// グラフの表示（BtnC 短押しで切替）
enum View : uint8_t {
    VIEW_PULSE,
    VIEW_IR_RED,
    VIEW_RAW,
    VIEW_HR_TREND,
    VIEW_SPO2_TREND,
    VIEW_IBI,
    VIEW_HRV,
    VIEW_POINCARE,
    VIEW_SIGNAL,
    VIEW_COUNT,
};
static const char* const VIEW_NAMES[VIEW_COUNT] = {
    "Pulse", "IR + Red", "Raw IR / Red", "HR trend", "SpO2 trend",
    "IBI", "HRV (RMSSD)", "Poincare", "Signal",
};
static uint8_t currentView = VIEW_PULSE;

// 色（PC アプリのグラフと揃える）
static constexpr uint16_t COL_IR = 0x4E1E;      // #4fc3f7
static constexpr uint16_t COL_RED = 0xEA8A;     // #ef5350
static constexpr uint16_t COL_BPM = 0xFEA0;     // #ffd600（黄色）
static constexpr uint16_t COL_SPO2 = 0x263B;    // #26c6da（シアン）
static constexpr uint16_t COL_GRID = 0x2104;
static constexpr uint16_t COL_DIM = 0x7BEF;     // 灰色の文字

// 画面レイアウト（DISPLAY_ROTATION から setup() で計算）
enum class Edge { Bottom, Right, Top, Left };
struct Layout {
    Edge buttonEdge;  // 本体のタッチボタンがある辺
    int cx, cy;       // ボタン名の帯を除いた表示領域
    int cw, ch;
    int infoH;        // 上段（数値表示）の高さ。残りが脈波
    bool wide;        // 横向きレイアウトか
};
static Layout layout;
static constexpr int LABEL_STRIP_H = 24;  // ボタンが上下の辺にあるときの帯の高さ
static constexpr int LABEL_STRIP_W = 40;  // ボタンが左右の辺にあるときの帯の幅

static M5Canvas infoCanvas(&M5.Display);
static M5Canvas waveCanvas(&M5.Display);
static uint32_t lastInfoDraw = 0;
static uint32_t lastWaveDraw = 0;

static char toastText[48] = "";
static uint32_t toastUntil = 0;

// ---------------------------------------------------------------------------
// 送信
// ---------------------------------------------------------------------------
static void emitLine(const char* line) {
    if (!txEnabled) return;
    if (txMode == TxMode::Serial) {
        Serial.println(line);
    } else {
#if HAS_WIFI_CONFIG
        if (WiFi.status() == WL_CONNECTED) {
            udp.beginPacket(UDP_TARGET_IP, UDP_TARGET_PORT);
            udp.print(line);
            udp.print('\n');
            udp.endPacket();
        }
#endif
    }
}

static void emitInfo() {
    char buf[96];
    snprintf(buf, sizeof(buf), "{\"t\":%lu,\"type\":\"info\",\"fw\":\"%s\",\"mode\":\"%s\"}",
             (unsigned long)millis(), FW_VERSION, txMode == TxMode::Serial ? "serial" : "udp");
    emitLine(buf);
}

static void emitRaw(uint32_t t, uint16_t ir, uint16_t red) {
    char buf[80];
    snprintf(buf, sizeof(buf), "{\"t\":%lu,\"type\":\"raw\",\"ir\":%u,\"red\":%u}",
             (unsigned long)t, ir, red);
    emitLine(buf);
}

static void emitVital(uint32_t t) {
    char buf[96];
    snprintf(buf, sizeof(buf), "{\"t\":%lu,\"type\":\"vital\",\"bpm\":%.1f,\"spo2\":%u,\"finger\":%d}",
             (unsigned long)t, fingerOn ? bpm : 0.0f, fingerOn ? spo2 : 0, fingerOn ? 1 : 0);
    emitLine(buf);
}

static void emitBeat(uint32_t t) {
    char buf[48];
    snprintf(buf, sizeof(buf), "{\"t\":%lu,\"type\":\"beat\"}", (unsigned long)t);
    emitLine(buf);
}

static void showToast(const char* text) {
    strncpy(toastText, text, sizeof(toastText) - 1);
    toastText[sizeof(toastText) - 1] = '\0';
    toastUntil = millis() + 1500;
}

// ---------------------------------------------------------------------------
// センサー
// ---------------------------------------------------------------------------
static bool initSensor() {
    // MAX30100::begin() は内部で Wire.begin() を呼ぶが、既に開始済みのバスはそのまま使われる
    if (!sensor.begin()) return false;
    sensor.setMode(MAX30100_MODE_SPO2_HR);
    sensor.setLedsCurrent(IR_CURRENTS[irCurrentIndex], RED_CURRENT);
    return true;
}

// 拍動ごとに拍動間隔（IBI）と RMSSD を更新する
static void recordBeatInterval() {
    if (hasLastBeat) {
        const uint32_t ibi = (sampleCount - lastBeatSample) * SAMPLE_PERIOD_MS;
        if (ibi >= IBI_MIN_MS && ibi <= IBI_MAX_MS) {
            ibiHist.push((uint16_t)ibi);
            currentRmssd = computeRmssd(ibiHist, RMSSD_WINDOW, &rmssdPairs);
            if (rmssdPairs >= RMSSD_MIN_PAIRS) rmssdHist.push(currentRmssd);
        } else if (ibiHist.size() == 0 || ibiHist.last() != 0) {
            ibiHist.push(0);  // 範囲外の間隔は途切れとして扱う
        }
    }
    hasLastBeat = true;
    lastBeatSample = sampleCount;
}

// 1 サンプル（100Hz）ごとの処理。PulseOximeter::checkSample() と同等。
static void processSample(uint16_t ir, uint16_t red) {
    const uint32_t now = millis();
    ++sampleCount;

    irAvg = irAvg * 0.98f + ir * 0.02f;
    redAvg = redAvg * 0.98f + red * 0.02f;
    const bool wasFingerOn = fingerOn;
    fingerOn = irAvg > FINGER_IR_THRESHOLD;
    if (wasFingerOn && !fingerOn && hasLastBeat) {
        // 指を離したら IBI の連続性を切る
        hasLastBeat = false;
        if (ibiHist.size() > 0 && ibiHist.last() != 0) ibiHist.push(0);
    }

    const float irAC = irDC.step(ir);
    const float redAC = redDC.step(red);
    const float pulse = pulseLpf.step(-irAC);
    const float redPulse = redPulseLpf.step(-redAC);
    const bool beat = beatDetector.addSample(pulse);

    if (beatDetector.getRate() > 0) {
        detecting = true;
        spo2Calc.update(irAC, redAC, beat);
    } else if (detecting) {
        detecting = false;
        spo2Calc.reset();
    }
    bpm = beatDetector.getRate();
    spo2 = spo2Calc.getSpO2();

    if (beat && fingerOn) {
        lastBeatAt = now;
        pendingBeatMark = true;
        recordBeatInterval();
        emitBeat(now);
    }

    if (++rawCounter >= RAW_DECIMATION) {
        rawCounter = 0;
        emitRaw(now, ir, red);
        pulseIrHist.push(fingerOn ? pulse : 0.0f);
        pulseRedHist.push(fingerOn ? redPulse : 0.0f);
        rawIrHist.push(ir);
        rawRedHist.push(red);
        beatMarkHist.push(pendingBeatMark ? 1 : 0);
        pendingBeatMark = false;
    }
}

static void updateSensor() {
    const uint32_t now = millis();
    if (!sensorReady) {
        if (now - lastSensorRetry >= SENSOR_RETRY_MS) {
            lastSensorRetry = now;
            sensorReady = initSensor();
        }
        return;
    }

    sensor.update();
    uint16_t ir, red;
    while (sensor.getRawValues(&ir, &red)) {
        processSample(ir, red);
    }

    if (now - lastVitalSent >= VITAL_INTERVAL_MS) {
        lastVitalSent = now;
        emitVital(now);
        bpmHist.push(fingerOn ? bpm : 0.0f);
        spo2Hist.push(fingerOn ? spo2 : 0);
    }
}

// ---------------------------------------------------------------------------
// 画面
// ---------------------------------------------------------------------------
// 回転値ごとに、本体のタッチボタン（A/B/C）が画面のどの辺に来るか。
// 実機確認: 回転 2 ではボタンが画面の左側に来る（当初 右側と想定していたのは誤り）。
static Edge buttonEdgeFor(uint8_t rotation) {
    switch (rotation & 3) {
        case 0: return Edge::Right;
        case 1: return Edge::Bottom;
        case 2: return Edge::Left;
        default: return Edge::Top;
    }
}

static void computeLayout() {
    const int w = M5.Display.width();
    const int h = M5.Display.height();
    layout.buttonEdge = buttonEdgeFor(DISPLAY_ROTATION);
    layout.cx = 0;
    layout.cy = 0;
    layout.cw = w;
    layout.ch = h;
    switch (layout.buttonEdge) {
        case Edge::Bottom: layout.ch -= LABEL_STRIP_H; break;
        case Edge::Top: layout.cy = LABEL_STRIP_H; layout.ch -= LABEL_STRIP_H; break;
        case Edge::Right: layout.cw -= LABEL_STRIP_W; break;
        case Edge::Left: layout.cx = LABEL_STRIP_W; layout.cw -= LABEL_STRIP_W; break;
    }
    layout.wide = layout.cw >= 300;
    layout.infoH = layout.wide ? 100 : 150;
}

static void drawStatusLine(M5Canvas& c, int x, int y) {
    c.setFont(&fonts::Font2);
    c.setTextColor(TFT_LIGHTGREY);
    c.setCursor(x, y);
    c.printf("%s TX:%s", txMode == TxMode::Serial ? "SERIAL" : "UDP", txEnabled ? "ON" : "OFF");
    if (txMode == TxMode::Udp) {
        c.setTextColor(WiFi.status() == WL_CONNECTED ? TFT_GREEN : TFT_ORANGE);
        c.print(WiFi.status() == WL_CONNECTED ? " WiFi OK" : " WiFi ...");
    }
}

static void formatBpm(char* buf, size_t n) {
    if (bpm > 0) snprintf(buf, n, "%3d", (int)(bpm + 0.5f));
    else snprintf(buf, n, "---");
}

static void formatSpo2(char* buf, size_t n) {
    if (spo2 > 0) snprintf(buf, n, "%u%%", spo2);
    else snprintf(buf, n, "--%%");
}

// 横向き（幅 320）の上段
static void drawInfoWide(M5Canvas& c, bool beatFlash) {
    const int w = layout.cw;
    drawStatusLine(c, 4, 4);
    c.setTextColor(TFT_LIGHTGREY);
    c.setTextDatum(top_right);
    c.drawString(String("LED ") + IR_CURRENT_LABELS[irCurrentIndex] + "mA", w - 4, 4);
    c.setTextDatum(top_left);

    if (!sensorReady) {
        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_RED);
        c.drawString("MAX30100 not found", 10, 40);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("Check Port A wiring (SDA=32, SCL=33)", 10, 70);
    } else if (!fingerOn) {
        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_DARKGREY);
        c.drawString("Place your finger", 10, 40);
    } else {
        char buf[16];
        c.setFont(&fonts::Font7);
        c.setTextColor(TFT_WHITE);
        formatBpm(buf, sizeof(buf));
        c.drawString(buf, 10, 26);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("BPM", 112, 70);

        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_CYAN);
        formatSpo2(buf, sizeof(buf));
        c.drawString(buf, 170, 40);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("SpO2", 170, 70);
    }
    c.fillCircle(w - 30, 56, 14, beatFlash ? TFT_RED : 0x3000);
}

// 縦向き（幅 200 前後）の上段
static void drawInfoNarrow(M5Canvas& c, bool beatFlash) {
    const int w = layout.cw;
    drawStatusLine(c, 4, 4);
    c.setFont(&fonts::Font2);
    c.setTextColor(TFT_LIGHTGREY);
    c.drawString(String("LED ") + IR_CURRENT_LABELS[irCurrentIndex] + "mA", 4, 22);

    if (!sensorReady) {
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_RED);
        c.drawString("MAX30100", 6, 52);
        c.drawString("not found", 6, 70);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("Check Port A", 6, 94);
        c.drawString("SDA=32 SCL=33", 6, 112);
    } else if (!fingerOn) {
        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_DARKGREY);
        c.drawString("Place your", 6, 56);
        c.drawString("finger", 6, 84);
    } else {
        char buf[16];
        c.setFont(&fonts::Font7);
        c.setTextColor(TFT_WHITE);
        formatBpm(buf, sizeof(buf));
        c.drawString(buf, 6, 44);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("BPM", 6, 94);

        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_CYAN);
        formatSpo2(buf, sizeof(buf));
        c.drawString(buf, 70, 98);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("SpO2", 140, 104);
    }
    c.fillCircle(w - 18, 62, 12, beatFlash ? TFT_RED : 0x3000);
}

static void drawInfo() {
    const uint32_t now = millis();
    auto& c = infoCanvas;
    c.fillScreen(TFT_BLACK);
    const bool beatFlash = fingerOn && (now - lastBeatAt < 250);
    if (layout.wide) drawInfoWide(c, beatFlash);
    else drawInfoNarrow(c, beatFlash);

    // トースト（上段の一番下）
    if (now < toastUntil) {
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_YELLOW, TFT_BLACK);
        c.drawString(toastText, 4, layout.infoH - 20);
    }
    c.pushSprite(layout.cx, layout.cy);
}

// ---- グラフ描画の共通部品 -------------------------------------------------
struct Rect {
    int x, y, w, h;
};

// get(i) で得られる n 個の値（NaN は無視）の最小・最大。有効な値が無ければ false
template <typename F>
static bool rangeOf(int n, F get, float& lo, float& hi) {
    lo = 1e9f;
    hi = -1e9f;
    for (int i = 0; i < n; ++i) {
        const float v = get(i);
        if (isnan(v)) continue;
        lo = min(lo, v);
        hi = max(hi, v);
    }
    return lo <= hi;
}

// 範囲が minSpan より狭ければ中心を保って広げ、上下に余白を付ける
static void padRange(float& lo, float& hi, float minSpan, float padRatio = 0.1f) {
    if (hi - lo < minSpan) {
        const float mid = (lo + hi) / 2;
        lo = mid - minSpan / 2;
        hi = mid + minSpan / 2;
    }
    const float pad = (hi - lo) * padRatio;
    lo -= pad;
    hi += pad;
}

static int valueToY(const Rect& r, float v, float lo, float hi) {
    const float t = (v - lo) / (hi - lo);
    return r.y + r.h - 1 - (int)(t * (r.h - 1));
}

// 最新の n 点を右寄せで折れ線にする（点の間隔 step px）。NaN の所で線を切る
template <typename F>
static void plotLine(M5Canvas& c, const Rect& r, int n, F get, float lo, float hi, uint16_t color, int step = 1) {
    int prevX = -1, prevY = -1;
    for (int i = 0; i < n; ++i) {
        const float v = get(i);
        const int x = r.x + r.w - 1 - (n - 1 - i) * step;
        if (isnan(v) || x < r.x) {
            prevX = -1;
            continue;
        }
        const int y = valueToY(r, v, lo, hi);
        if (prevX >= 0) c.drawLine(prevX, prevY, x, y, color);
        else c.drawPixel(x, y, color);
        prevX = x;
        prevY = y;
    }
}

// 目盛り線と値ラベル（左端）
static void drawGridLine(M5Canvas& c, const Rect& r, float v, float lo, float hi, const char* fmt) {
    const int y = valueToY(r, v, lo, hi);
    c.drawFastHLine(r.x, y, r.w, COL_GRID);
    char buf[16];
    snprintf(buf, sizeof(buf), fmt, v);
    c.setFont(&fonts::Font0);
    c.setTextColor(COL_DIM);
    c.setTextDatum(bottom_left);
    c.drawString(buf, r.x + 2, y - 1);
    c.setTextDatum(top_left);
}

// 右上に現在値などを表示
static void drawValueRight(M5Canvas& c, int y, const char* text, uint16_t color) {
    c.setFont(&fonts::Font2);
    c.setTextColor(color);
    c.setTextDatum(top_right);
    c.drawString(text, c.width() - 4, y);
    c.setTextDatum(top_left);
}

static void drawCentered(M5Canvas& c, const Rect& r, const char* text, uint16_t color) {
    c.setFont(&fonts::Font2);
    c.setTextColor(color);
    c.setTextDatum(middle_center);
    c.drawString(text, r.x + r.w / 2, r.y + r.h / 2);
    c.setTextDatum(top_left);
}

// ---- 各表示 ---------------------------------------------------------------
// 1. 脈波（IR）＋拍動マーカー
static void drawViewPulse(M5Canvas& c, const Rect& r) {
    const int n = min(pulseIrHist.size(), r.w);
    const int base = pulseIrHist.size() - n;
    for (int i = 0; i < n; ++i) {
        if (beatMarkHist.at(beatMarkHist.size() - n + i)) {
            c.drawFastVLine(r.x + r.w - n + i, r.y, r.h, 0x6000);  // 暗い赤の縦線
        }
    }
    auto get = [&](int i) { return pulseIrHist.at(base + i); };
    float lo, hi;
    if (!rangeOf(n, get, lo, hi)) return;
    padRange(lo, hi, 1.0f, 0.05f);
    plotLine(c, r, n, get, lo, hi, TFT_GREEN);
}

// 2. IR と Red の脈波（それぞれ自動スケール）
static void drawViewIrRed(M5Canvas& c, const Rect& r) {
    const int n = min(pulseIrHist.size(), r.w);
    const int base = pulseIrHist.size() - n;
    auto getIr = [&](int i) { return pulseIrHist.at(base + i); };
    auto getRed = [&](int i) { return pulseRedHist.at(base + i); };
    float lo, hi;
    if (rangeOf(n, getRed, lo, hi)) {
        padRange(lo, hi, 1.0f, 0.05f);
        plotLine(c, r, n, getRed, lo, hi, COL_RED);
    }
    if (rangeOf(n, getIr, lo, hi)) {
        padRange(lo, hi, 1.0f, 0.05f);
        plotLine(c, r, n, getIr, lo, hi, COL_IR);
    }
    drawValueRight(c, 0, "IR", COL_IR);
    c.setTextColor(COL_RED);
    c.setTextDatum(top_right);
    c.drawString("Red", c.width() - 28, 0);
    c.setTextDatum(top_left);
}

// 3. IR / Red 生データ（上下 2 段）
static void drawViewRaw(M5Canvas& c, const Rect& r) {
    const int n = min(rawIrHist.size(), r.w);
    const int base = rawIrHist.size() - n;
    const Rect top = {r.x, r.y, r.w, r.h / 2 - 2};
    const Rect bottom = {r.x, r.y + r.h / 2 + 2, r.w, r.h / 2 - 2};
    auto getIr = [&](int i) { return (float)rawIrHist.at(base + i); };
    auto getRed = [&](int i) { return (float)rawRedHist.at(base + i); };
    float lo, hi;
    char buf[24];
    if (rangeOf(n, getIr, lo, hi)) {
        padRange(lo, hi, 20.0f, 0.05f);
        plotLine(c, top, n, getIr, lo, hi, COL_IR);
        snprintf(buf, sizeof(buf), "IR %u", rawIrHist.last());
        drawValueRight(c, top.y, buf, COL_IR);
    }
    c.drawFastHLine(r.x, r.y + r.h / 2, r.w, COL_GRID);
    if (rangeOf(n, getRed, lo, hi)) {
        padRange(lo, hi, 20.0f, 0.05f);
        plotLine(c, bottom, n, getRed, lo, hi, COL_RED);
        snprintf(buf, sizeof(buf), "Red %u", rawRedHist.last());
        drawValueRight(c, bottom.y, buf, COL_RED);
    }
}

// 4 / 5. 1 秒ごとのトレンド（0 は指なしとして線を切る）
template <typename H>
static void drawTrend(M5Canvas& c, const Rect& r, const H& hist, uint16_t color, float minSpan, const char* unit,
                      const char* gridFmt) {
    const int n = min(hist.size(), r.w);
    const int base = hist.size() - n;
    auto get = [&](int i) {
        const float v = (float)hist.at(base + i);
        return v > 0 ? v : NAN;
    };
    float lo, hi;
    if (!rangeOf(n, get, lo, hi)) {
        drawCentered(c, r, "No data yet", COL_DIM);
        return;
    }
    padRange(lo, hi, minSpan);
    drawGridLine(c, r, ceilf(lo), lo, hi, gridFmt);
    drawGridLine(c, r, floorf(hi), lo, hi, gridFmt);
    plotLine(c, r, n, get, lo, hi, color);
    const float latest = get(n - 1);
    char buf[24];
    if (isnan(latest)) snprintf(buf, sizeof(buf), "-- %s", unit);
    else snprintf(buf, sizeof(buf), "%.1f %s", latest, unit);
    drawValueRight(c, 0, buf, color);
    snprintf(buf, sizeof(buf), "%ds", n);
    c.setFont(&fonts::Font0);
    c.setTextColor(COL_DIM);
    c.setTextDatum(bottom_right);
    c.drawString(buf, r.x + r.w - 2, r.y + r.h - 1);
    c.setTextDatum(top_left);
}

// 6. 拍動間隔（タコグラム）。1 拍 = 1 本の棒
static void drawViewIbi(M5Canvas& c, const Rect& r) {
    constexpr int BAR = 4;  // 棒 3px + 隙間 1px
    const int n = min(ibiHist.size(), r.w / BAR);
    const int base = ibiHist.size() - n;
    auto get = [&](int i) {
        const uint16_t v = ibiHist.at(base + i);
        return v ? (float)v : NAN;
    };
    float lo, hi;
    if (!rangeOf(n, get, lo, hi)) {
        drawCentered(c, r, "Waiting for beats", COL_DIM);
        return;
    }
    padRange(lo, hi, 200.0f);
    drawGridLine(c, r, lo + (hi - lo) * 0.1f, lo, hi, "%.0f");
    drawGridLine(c, r, hi - (hi - lo) * 0.1f, lo, hi, "%.0f");
    for (int i = 0; i < n; ++i) {
        const float v = get(i);
        if (isnan(v)) continue;
        const int x = r.x + r.w - (n - i) * BAR;
        const int y = valueToY(r, v, lo, hi);
        c.fillRect(x, y, BAR - 1, r.y + r.h - y, i == n - 1 ? TFT_WHITE : TFT_ORANGE);
    }
    char buf[24];
    const uint16_t latest = ibiHist.last();
    if (latest) snprintf(buf, sizeof(buf), "%u ms", latest);
    else snprintf(buf, sizeof(buf), "-- ms");
    drawValueRight(c, 0, buf, TFT_ORANGE);
}

// 7. 心拍変動（RMSSD）の推移と現在値
static void drawViewHrv(M5Canvas& c, const Rect& r) {
    char buf[32];
    if (rmssdPairs < RMSSD_MIN_PAIRS || rmssdHist.size() == 0) {
        snprintf(buf, sizeof(buf), "Collecting %d/%d", rmssdPairs, RMSSD_MIN_PAIRS);
        drawCentered(c, r, buf, COL_DIM);
        return;
    }
    constexpr int STEP = 3;
    const int n = min(rmssdHist.size(), r.w / STEP);
    const int base = rmssdHist.size() - n;
    auto get = [&](int i) { return rmssdHist.at(base + i); };
    float lo, hi;
    rangeOf(n, get, lo, hi);
    padRange(lo, hi, 20.0f);
    if (lo < 0) lo = 0;
    drawGridLine(c, r, ceilf(lo), lo, hi, "%.0f");
    drawGridLine(c, r, floorf(hi), lo, hi, "%.0f");
    plotLine(c, r, n, get, lo, hi, TFT_MAGENTA, STEP);
    snprintf(buf, sizeof(buf), "%.0f ms", currentRmssd);
    drawValueRight(c, 0, buf, TFT_MAGENTA);
}

// 8. ポアンカレプロット（横: 1 つ前の IBI、縦: 今の IBI）
static void drawViewPoincare(M5Canvas& c, const Rect& r) {
    constexpr int MAX_POINTS = 100;
    const int n = min(ibiHist.size(), MAX_POINTS + 1);
    const int base = ibiHist.size() - n;
    float lo = 1e9f, hi = -1e9f;
    int pairs = 0;
    for (int i = 1; i < n; ++i) {
        const uint16_t a = ibiHist.at(base + i - 1), b = ibiHist.at(base + i);
        if (!a || !b) continue;
        lo = min(lo, (float)min(a, b));
        hi = max(hi, (float)max(a, b));
        ++pairs;
    }
    if (pairs == 0) {
        drawCentered(c, r, "Waiting for beats", COL_DIM);
        return;
    }
    padRange(lo, hi, 300.0f);
    const int side = min(r.w, r.h) - 2;
    const Rect sq = {r.x + (r.w - side) / 2, r.y + (r.h - side) / 2, side, side};
    c.drawRect(sq.x, sq.y, sq.w, sq.h, COL_GRID);
    c.drawLine(sq.x, sq.y + sq.h - 1, sq.x + sq.w - 1, sq.y, COL_GRID);  // 対角線（前後の IBI が等しい）
    auto toX = [&](float v) { return sq.x + (int)((v - lo) / (hi - lo) * (sq.w - 1)); };
    auto toY = [&](float v) { return sq.y + sq.h - 1 - (int)((v - lo) / (hi - lo) * (sq.h - 1)); };
    int idx = 0;
    for (int i = 1; i < n; ++i) {
        const uint16_t a = ibiHist.at(base + i - 1), b = ibiHist.at(base + i);
        if (!a || !b) continue;
        ++idx;
        const bool latest = (idx == pairs);
        // 古い点ほど暗く
        const uint8_t level = 80 + (uint8_t)(175 * idx / pairs);
        const uint16_t color = latest ? TFT_WHITE : c.color565(level, level / 2, 0);
        c.fillCircle(toX(a), toY(b), latest ? 3 : 1, color);
    }
    char buf[24];
    snprintf(buf, sizeof(buf), "%.0f-%.0f", lo, hi);
    c.setFont(&fonts::Font0);
    c.setTextColor(COL_DIM);
    c.setTextDatum(bottom_right);
    c.drawString(buf, sq.x + sq.w - 2, sq.y + sq.h - 2);
    c.setTextDatum(top_left);
}

// 9. 信号の質: IR / Red の明るさ（指の接触）と灌流指標（脈の振れ幅 ÷ 平均値）
static void drawMeter(M5Canvas& c, int x, int y, int w, const char* label, float ratio, uint16_t color,
                      const char* valueText, float markRatio = -1) {
    c.setFont(&fonts::Font0);
    c.setTextColor(TFT_LIGHTGREY);
    c.drawString(label, x, y);
    c.setTextDatum(top_right);
    c.drawString(valueText, x + w, y);
    c.setTextDatum(top_left);
    const int by = y + 10;
    c.drawRect(x, by, w, 10, COL_GRID);
    ratio = constrain(ratio, 0.0f, 1.0f);
    c.fillRect(x + 1, by + 1, (int)((w - 2) * ratio), 8, color);
    if (markRatio >= 0) {
        const int mx = x + (int)((w - 1) * constrain(markRatio, 0.0f, 1.0f));
        c.drawFastVLine(mx, by - 2, 14, TFT_WHITE);  // 指検出のしきい値
    }
}

static void drawViewSignal(M5Canvas& c, const Rect& r) {
    // 灌流指標（PI）: 直近 2 秒（100 サンプル）の脈波の振れ幅 ÷ IR の平均
    const int n = min(pulseIrHist.size(), 100);
    float lo, hi;
    float pi = 0;
    if (fingerOn && rangeOf(n, [&](int i) { return pulseIrHist.at(pulseIrHist.size() - n + i); }, lo, hi) &&
        irAvg > 0) {
        pi = (hi - lo) / irAvg * 100.0f;
    }
    const int x = r.x + 4, w = r.w - 8;
    const int rowH = max(26, r.h / 4);
    char buf[24];
    snprintf(buf, sizeof(buf), "%.0f", irAvg);
    drawMeter(c, x, r.y + 2, w, "IR level", irAvg / 65535.0f, fingerOn ? TFT_GREEN : COL_DIM, buf,
              FINGER_IR_THRESHOLD / 65535.0f);
    snprintf(buf, sizeof(buf), "%.0f", redAvg);
    drawMeter(c, x, r.y + 2 + rowH, w, "Red level", redAvg / 65535.0f, COL_RED, buf);
    snprintf(buf, sizeof(buf), "%.2f %%", pi);
    const uint16_t piColor = pi < 0.3f ? TFT_RED : (pi < 1.0f ? TFT_YELLOW : TFT_GREEN);
    drawMeter(c, x, r.y + 2 + rowH * 2, w, "Perfusion (PI)", pi / 5.0f, piColor, buf);
    c.setFont(&fonts::Font0);
    c.setTextColor(TFT_LIGHTGREY);
    snprintf(buf, sizeof(buf), "Finger: %s  LED %smA", fingerOn ? "yes" : "no", IR_CURRENT_LABELS[irCurrentIndex]);
    c.drawString(buf, x, r.y + 2 + rowH * 3);
}

static void drawGraph() {
    auto& c = waveCanvas;
    const int w = c.width();
    const int h = c.height();
    c.fillScreen(TFT_BLACK);
    c.drawFastHLine(0, 0, w, COL_GRID);

    // 左上に表示名（番号/総数）
    char title[32];
    snprintf(title, sizeof(title), "%d/%d %s", currentView + 1, VIEW_COUNT, VIEW_NAMES[currentView]);
    c.setFont(&fonts::Font2);
    c.setTextColor(COL_DIM);
    c.drawString(title, 4, 2);

    const Rect r = {0, 20, w, h - 22};
    if (!sensorReady) {
        drawCentered(c, r, "No sensor", COL_DIM);
    } else {
        switch (currentView) {
            case VIEW_PULSE: drawViewPulse(c, r); break;
            case VIEW_IR_RED: drawViewIrRed(c, r); break;
            case VIEW_RAW: drawViewRaw(c, r); break;
            case VIEW_HR_TREND: drawTrend(c, r, bpmHist, COL_BPM, 10.0f, "bpm", "%.0f"); break;
            case VIEW_SPO2_TREND: drawTrend(c, r, spo2Hist, COL_SPO2, 4.0f, "%", "%.0f"); break;
            case VIEW_IBI: drawViewIbi(c, r); break;
            case VIEW_HRV: drawViewHrv(c, r); break;
            case VIEW_POINCARE: drawViewPoincare(c, r); break;
            case VIEW_SIGNAL: drawViewSignal(c, r); break;
            default: break;
        }
    }
    c.pushSprite(layout.cx, layout.cy + layout.infoH);
}

// 本体のタッチボタンに近い辺に、ボタンの役割を表示する
static void drawButtonLabels() {
    const int w = M5.Display.width();
    const int h = M5.Display.height();
    const bool vertical = (layout.buttonEdge == Edge::Left || layout.buttonEdge == Edge::Right);
    const char* const labels[3] = {"MODE", vertical ? "TX" : "TX ON/OFF", vertical ? "VIEW" : "VIEW/LED"};

    M5.Display.setFont(&fonts::Font2);
    M5.Display.setTextColor(TFT_WHITE, TFT_BLACK);
    M5.Display.setTextDatum(middle_center);
    for (int i = 0; i < 3; ++i) {
        // A/B/C の中心は、ボタンが並ぶ辺の 1/6, 3/6, 5/6 の位置
        const int slot = 2 * i + 1;
        int x = 0, y = 0;
        switch (layout.buttonEdge) {
            case Edge::Bottom: x = w * slot / 6; y = h - LABEL_STRIP_H / 2; break;          // A が左
            case Edge::Top: x = w * (6 - slot) / 6; y = LABEL_STRIP_H / 2; break;           // A が右
            // 左右の辺の並び順は実機で確認済み（回転 2 = 左辺で A が下）
            case Edge::Right: x = w - LABEL_STRIP_W / 2; y = h * slot / 6; break;           // A が上
            case Edge::Left: x = LABEL_STRIP_W / 2; y = h * (6 - slot) / 6; break;          // A が下
        }
        M5.Display.drawString(labels[i], x, y);
    }
    M5.Display.setTextDatum(top_left);
}

// ---------------------------------------------------------------------------
// ボタン
// ---------------------------------------------------------------------------
static void handleButtons() {
    if (M5.BtnA.wasPressed()) {
#if HAS_WIFI_CONFIG
        txMode = (txMode == TxMode::Serial) ? TxMode::Udp : TxMode::Serial;
        showToast(txMode == TxMode::Serial ? "Mode: Serial" : "Mode: UDP");
        emitInfo();
#else
        showToast("No WiFi config (secrets.h)");
#endif
    }
    if (M5.BtnB.wasPressed()) {
        txEnabled = !txEnabled;
        showToast(txEnabled ? "TX: ON" : "TX: OFF");
        if (txEnabled) emitInfo();
    }
    // BtnC: 長押しで IR LED 電流、短押し（離したとき）でグラフの表示を切替
    if (M5.BtnC.wasHold()) {
        irCurrentIndex = (irCurrentIndex + 1) % IR_CURRENT_COUNT;
        if (sensorReady) sensor.setLedsCurrent(IR_CURRENTS[irCurrentIndex], RED_CURRENT);
        char buf[32];
        snprintf(buf, sizeof(buf), "IR LED: %s mA", IR_CURRENT_LABELS[irCurrentIndex]);
        showToast(buf);
    } else if (M5.BtnC.wasClicked()) {
        currentView = (currentView + 1) % VIEW_COUNT;
        prefs.putUChar("view", currentView);  // 電源を切っても最後の表示を覚えておく
        lastWaveDraw = 0;                     // すぐに描き直す
    }
}

// ---------------------------------------------------------------------------
// setup / loop
// ---------------------------------------------------------------------------
void setup() {
    auto cfg = M5.config();
    cfg.serial_baudrate = SERIAL_BAUD;
    M5.begin(cfg);

    // Port A を Arduino Wire で使う（M5Unified 側の外部 I2C は解放しておく）
    M5.Ex_I2C.release();
    Wire.begin(PORT_A_SDA, PORT_A_SCL, 400000);

    M5.BtnC.setHoldThresh(BTN_C_HOLD_MS);
    prefs.begin("m5hr", false);
    currentView = prefs.getUChar("view", VIEW_PULSE);
    if (currentView >= VIEW_COUNT) currentView = VIEW_PULSE;

    M5.Display.setRotation(DISPLAY_ROTATION);
    M5.Display.fillScreen(TFT_BLACK);
    computeLayout();
    infoCanvas.setColorDepth(16);
    infoCanvas.createSprite(layout.cw, layout.infoH);
    waveCanvas.setColorDepth(16);
    waveCanvas.createSprite(layout.cw, layout.ch - layout.infoH);
    drawButtonLabels();

#if HAS_WIFI_CONFIG
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
#endif

    sensorReady = initSensor();
    lastSensorRetry = millis();
    emitInfo();
}

void loop() {
    M5.update();
    handleButtons();
    updateSensor();

    const uint32_t now = millis();
    if (now - lastWaveDraw >= WAVE_REDRAW_MS) {
        lastWaveDraw = now;
        drawGraph();
        updateSensor();  // 描画で時間を使った分、FIFO が溢れないよう読み出す
    }
    if (now - lastInfoDraw >= INFO_REDRAW_MS) {
        lastInfoDraw = now;
        drawInfo();
    }
}
