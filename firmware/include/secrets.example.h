// Wi-Fi UDP 送信モード用の設定。
// このファイルを secrets.h という名前でコピーし、値を書き換えてください。
// secrets.h は Git 管理外（.gitignore 済み）。secrets.h が無い場合、UDP モードは無効になります。
#pragma once

#define WIFI_SSID     "your-ssid"
#define WIFI_PASSWORD "your-password"

// 送信先（Python アプリを動かす PC の IP アドレス）
#define UDP_TARGET_IP   "192.168.1.10"
#define UDP_TARGET_PORT 12000
