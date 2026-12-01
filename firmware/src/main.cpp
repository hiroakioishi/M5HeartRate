// M5HeartRate ファームウェア
// M5Stack Core2 + MAX30100 で心拍・SpO2・生データを取得し、JSON Lines で PC へ送信する。
// 通信プロトコルは notes/仕様.md §5 を参照。
//
// MAX30100lib の PulseOximeter クラスは生データ（IR/Red）を外部に出さないため、
// 同ライブラリの MAX30100 / フィルタ / BeatDetector / SpO2Calculator を直接組み合わせて
// PulseOximeter と同等の処理を行い、生データも取得できるようにしている。

#include <M5Unified.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>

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

static constexpr uint32_t INFO_REDRAW_MS = 200;
static constexpr uint32_t WAVE_REDRAW_MS = 40;
static constexpr uint32_t SENSOR_RETRY_MS = 1000;

// BtnC で切り替える IR LED 電流（感度）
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
static BeatDetector beatDetector;
static SpO2Calculator spo2Calc;

static bool sensorReady = false;
static uint32_t lastSensorRetry = 0;

static TxMode txMode = TxMode::Serial;
static bool txEnabled = true;
static size_t irCurrentIndex = IR_CURRENT_COUNT - 1;  // 既定 50mA（PulseOximeter の既定と同じ）

static float irAvg = 0.0f;
static bool fingerOn = false;
static float bpm = 0.0f;
static uint8_t spo2 = 0;
static bool detecting = false;
static uint8_t rawCounter = 0;
static uint32_t lastVitalSent = 0;
static uint32_t lastBeatAt = 0;

static WiFiUDP udp;

// 波形バッファ（フィルタ後の脈波、50Hz）
static constexpr int WAVE_W = 320;
static constexpr int WAVE_H = 112;
static float waveBuf[WAVE_W];
static int waveHead = 0;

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

// 1 サンプル（100Hz）ごとの処理。PulseOximeter::checkSample() と同等。
static void processSample(uint16_t ir, uint16_t red) {
    const uint32_t now = millis();

    irAvg = irAvg * 0.98f + ir * 0.02f;
    fingerOn = irAvg > FINGER_IR_THRESHOLD;

    const float irAC = irDC.step(ir);
    const float redAC = redDC.step(red);
    const float pulse = pulseLpf.step(-irAC);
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

    if (++rawCounter >= RAW_DECIMATION) {
        rawCounter = 0;
        emitRaw(now, ir, red);
        waveBuf[waveHead] = fingerOn ? pulse : 0.0f;
        waveHead = (waveHead + 1) % WAVE_W;
    }

    if (beat && fingerOn) {
        lastBeatAt = now;
        emitBeat(now);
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
    }
}

// ---------------------------------------------------------------------------
// 画面
// ---------------------------------------------------------------------------
static void drawInfo() {
    const uint32_t now = millis();
    auto& c = infoCanvas;
    c.fillScreen(TFT_BLACK);

    // ステータス行
    c.setFont(&fonts::Font2);
    c.setTextColor(TFT_LIGHTGREY);
    c.setCursor(4, 4);
    c.printf("%s  TX:%s", txMode == TxMode::Serial ? "SERIAL" : "UDP", txEnabled ? "ON" : "OFF");
    if (txMode == TxMode::Udp) {
        c.setTextColor(WiFi.status() == WL_CONNECTED ? TFT_GREEN : TFT_ORANGE);
        c.print(WiFi.status() == WL_CONNECTED ? "  WiFi OK" : "  WiFi ...");
    }
    c.setTextColor(TFT_LIGHTGREY);
    c.setTextDatum(top_right);
    c.drawString(String("LED ") + IR_CURRENT_LABELS[irCurrentIndex] + "mA", 316, 4);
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
        // BPM
        c.setFont(&fonts::Font7);
        c.setTextColor(TFT_WHITE);
        char buf[16];
        if (bpm > 0) snprintf(buf, sizeof(buf), "%3d", (int)(bpm + 0.5f));
        else snprintf(buf, sizeof(buf), "---");
        c.drawString(buf, 10, 26);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("BPM", 112, 70);

        // SpO2
        c.setFont(&fonts::Font4);
        c.setTextColor(TFT_CYAN);
        if (spo2 > 0) snprintf(buf, sizeof(buf), "%u%%", spo2);
        else snprintf(buf, sizeof(buf), "--%%");
        c.drawString(buf, 170, 40);
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_LIGHTGREY);
        c.drawString("SpO2", 170, 70);
    }

    // 拍動インジケーター
    const bool beatFlash = fingerOn && (now - lastBeatAt < 250);
    c.fillCircle(290, 56, 14, beatFlash ? TFT_RED : 0x3000);

    // トースト
    if (now < toastUntil) {
        c.setFont(&fonts::Font2);
        c.setTextColor(TFT_YELLOW, TFT_BLACK);
        c.drawString(toastText, 4, 80);
    }

    c.pushSprite(0, 0);
}

static void drawWave() {
    auto& c = waveCanvas;
    c.fillScreen(TFT_BLACK);
    c.drawFastHLine(0, 0, WAVE_W, 0x2104);

    float vmin = 1e9f, vmax = -1e9f;
    for (int i = 0; i < WAVE_W; ++i) {
        vmin = min(vmin, waveBuf[i]);
        vmax = max(vmax, waveBuf[i]);
    }
    float range = vmax - vmin;
    if (range < 1.0f) range = 1.0f;

    int prevY = -1;
    for (int x = 0; x < WAVE_W; ++x) {
        const float v = waveBuf[(waveHead + x) % WAVE_W];
        const int y = (WAVE_H - 6) - (int)((v - vmin) / range * (WAVE_H - 12));
        if (prevY >= 0) c.drawLine(x - 1, prevY, x, y, TFT_GREEN);
        prevY = y;
    }
    c.pushSprite(0, 104);
}

static void drawButtonLabels() {
    M5.Display.fillRect(0, 216, 320, 24, TFT_BLACK);
    M5.Display.setFont(&fonts::Font2);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.setTextDatum(middle_center);
    M5.Display.drawString("MODE", 53, 228);
    M5.Display.drawString("TX ON/OFF", 160, 228);
    M5.Display.drawString("LED", 267, 228);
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
    if (M5.BtnC.wasPressed()) {
        irCurrentIndex = (irCurrentIndex + 1) % IR_CURRENT_COUNT;
        if (sensorReady) sensor.setLedsCurrent(IR_CURRENTS[irCurrentIndex], RED_CURRENT);
        char buf[32];
        snprintf(buf, sizeof(buf), "IR LED: %s mA", IR_CURRENT_LABELS[irCurrentIndex]);
        showToast(buf);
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

    M5.Display.setRotation(1);
    M5.Display.fillScreen(TFT_BLACK);
    infoCanvas.setColorDepth(16);
    infoCanvas.createSprite(320, 100);
    waveCanvas.setColorDepth(16);
    waveCanvas.createSprite(WAVE_W, WAVE_H);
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
        drawWave();
        updateSensor();  // 描画で時間を使った分、FIFO が溢れないよう読み出す
    }
    if (now - lastInfoDraw >= INFO_REDRAW_MS) {
        lastInfoDraw = now;
        drawInfo();
    }
}
