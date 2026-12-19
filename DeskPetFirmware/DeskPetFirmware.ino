/*
 * 磁悬浮球桌宠 · 第五版固件（原生分辨率图层 + 视线跟随）
 * 板卡：微雪/斑梨 ESP32-S3-LCD-2.8C（无触摸版，480x480 圆屏）
 *
 * 表情、插画源文件在 ../artwork，RGB565 图层由 PSRAM 缓存。
 * 表情铺满整块圆屏，无彩色圆脸底、无白边。
 *
 * 控制方式（两种，命令完全相同）：
 *   1. BLE 蓝牙（主推）：设备名 DeskPet，Nordic UART Service
 *   2. 串口（调试）：CH343 口 2000000 波特
 *
 * 命令（一行一条，串口用 \n 结尾，BLE 直接发字符串）：
 *   PERF               -> 帧计数、上次呈现耗时、剩余 PSRAM
 *   FRAME              -> 仅串口，读回当前屏幕 RGB565 小端像素
 *   PING               -> PONG:READY
 *   LIST               -> LIST:happy,sad,angry,surprised,love,sleep,neutral,blink,stretch,drink,fish
 *   EXPR:<name>        -> OK:EXPR:<name>   （name 可为 fish，进入赛博鱼缸场景）
 *   NEXT               -> OK:EXPR:<下一个>
 *   MODE:fish / face   -> OK:MODE:<name>
 *   GAZE:<x>:<y>       -> OK:GAZE:<x>:<y>  （x/y -100..100，眼睛看的方向）
 *   GAZE:CENTER        -> 眼神回正
 *   GAZE:CIRCLE        -> 开启转圈演示（无人脸时的待机）
 *   BRIGHT:<0-100>     -> OK:BRIGHT:<n>
 *   STATUS             -> STATUS:expr=...,bright=...,eyes=0/1,scene=face/fish
 *   CLEAR / SDINFO
 *
 * OTA 空中升级（网页点按钮即可，无需插线）：
 *   OTASTATUS            -> 当前升级状态
 *   OTABEGIN:<size>:<md5>:<chunk> -> 开始，size=字节数，md5=32位hex，chunk=每块字节(可选,默认460)
 *   <裸hex 或 OTADATA:<hex>> -> 固件数据片段，可任意拆分，固件自动重组
 *   OTAEND               -> 校验并写入启动配置，成功后自动重启到新固件
 *   OTACANCEL            -> 取消升级
 *
 * 注意：RGB565 采用大端序（ESP32 esp_lcd RGB 面板默认），与官方 LVGL 一致。
 */

#include <Arduino.h>
#include <Update.h>        // OTA 空中升级：把新固件写进备用分区
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include "I2C_Driver.h"
#include "TCA9554PWR.h"
#include "Display_ST7701.h"
#include "SD_Card.h"

SET_LOOP_TASK_STACK_SIZE(24576);
#define SCR_W 480
#define SCR_H 480
#define BAUD  2000000

// ---------- BLE 配置 ----------
#define BLE_NAME      "DeskPet"
#define BLE_SVC_UUID  "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
#define BLE_RX_UUID   "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
#define BLE_TX_UUID   "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
static BLECharacteristic *pBleRx = nullptr;
static BLECharacteristic *pBleTx = nullptr;
static volatile bool bleConnected = false;
static BLEServer *bleSrv = nullptr;
// 断开后不直接在 BLE 回调里重启广播（OTA/异常掉线时直接在回调里 start 容易失败），
// 改为标记位交给 loop 里统一处理，更稳。
static volatile bool ble_adv_due = false;
static volatile unsigned long ble_adv_due_at = 0;
static bool pair_cue_active = false;        // 正在显示“可连接”提示画面
static unsigned long pair_cue_start = 0;

// ---------- BOOT 按键（GPIO0）----------
// 短按：踢掉当前占用蓝牙的设备（通常是电脑）→ 快速重新广播 → 屏幕提示可连接
// 长按 2.5 秒：软重启（卡死/OTA 卡住时当救砖键）
static void btn_pair_action();
static void poll_button();

// ---------- OTA 空中升级状态 ----------
// 固件通过 BLE/串口分块送进来，攒够后用 Update 库写进备用分区，MD5 校验通过才切换启动。
// 分区表本来就是 app0/app1 双分区，写的是"另一个"分区，当前固件不受影响，失败自动留在旧版。
static bool   ota_binary = false;
static bool   ota_active = false;     // 是否正在接收固件
static size_t ota_size = 0;           // 本次固件总字节数
static size_t ota_got = 0;            // 已接收字节数
static char   ota_md5[33] = {0};      // 期望的 MD5（32 位十六进制）
static String ota_err = "";           // 最近一次错误
static bool   ota_reboot_pending = false;  // OTA 完成后延迟重启（等响应发出）
static String ota_rxbuf = "";         // 累积的 hex 片段（BLE 会把长 hex 拆成多包）
static size_t ota_chunk = 460;        // 每逻辑块原始字节数（前端统一用 460）
static unsigned long ota_last_rx = 0; // 最近一次收到 OTA 数据的时间（断线 15 秒自动放弃）

// 判断是否为纯 hex 字符串（OTA 数据片段不带冒号，命令都带冒号）
static bool ota_isHex(const String &s) {
  if (!s.length()) return false;
  for (int i = 0; i < s.length(); i++) {
    char c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')))
      return false;
  }
  return true;
}

// 从累积缓冲里尽量解码出完整的块写入 flash
static String ota_flush(void) {
  ota_last_rx = millis();
  size_t need = ota_chunk * 2;
  while (ota_rxbuf.length() >= (int)need) {
    String frag = ota_rxbuf.substring(0, need);
    ota_rxbuf.remove(0, need);
    static uint8_t buf[512];
    auto hb = [](char ch) -> int {
      if (ch >= '0' && ch <= '9') return ch - '0';
      if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
      if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
      return -1;
    };
    for (size_t i = 0; i < ota_chunk; i++) {
      int hi = hb(frag[2 * i]), lo = hb(frag[2 * i + 1]);
      if (hi < 0 || lo < 0) { ota_err = "BAD_HEX"; return "ERR:OTADATA:BAD_HEX"; }
      buf[i] = (uint8_t)((hi << 4) | lo);
    }
    size_t w = Update.write(buf, ota_chunk);
    if (w != ota_chunk) { ota_err = String(Update.errorString()); return "ERR:OTADATA:WRITE"; }
    ota_got += w;
  }
  return "OK:OTADATA:" + String(ota_got) + "/" + String(ota_size);
}

#include "PetDisplay.h"
#include "OtaBlocks.h"

// ---------- 统一命令处理 ----------
static String exec_command(const String &cmd) {
  // OTA 期间：不带冒号的纯 hex = 固件数据片段（可能被 BLE 拆成多包，这里累积重组）
  if (ota_active && !ota_binary && ota_isHex(cmd)) {
    ota_rxbuf += cmd;
    return ota_flush();
  }

  if (cmd == "PERF") {
    String r = "PERF:frames=" + String(frame_count) + ",us=" + String(frame_us);
    r += ",max=" + String(frame_max) + ",at=" + String(last_present_ms);
    r += ",psram=" + String(ESP.getFreePsram()) + ",art=" + String(art != nullptr);
    frame_max=0;
    return r;
  }
  if (cmd == "OTACAPS") return "OTACAPS:B2";  // Older hosts continue to use B2.
  if (cmd == "OTAMETA" && !ota_active)
    return "OK:OTAMETA:Z3:" + ESP.getSketchMD5();
  if (ota_active && !cmd.startsWith("OTA") && cmd != "STATUS" && cmd != "PING")
    return "ERR:OTA_BUSY";
  if (cmd=="DESK" || cmd.startsWith("DESK:")) return desk_command(cmd);
  if (cmd.startsWith("ACT:")) {
    if (desk.quiet && cmd!="ACT:OFF") return "ERR:QUIET";
    return act_command(cmd);
  }
  if (cmd=="LIFE:1" || cmd=="LIFE:0") {
    lively=cmd.endsWith("1");
    dirty=true;
    return "OK:"+cmd;
  }
  if (cmd.startsWith("GAZE:") || cmd.startsWith("EYESONLY:") || cmd.startsWith("EXPR:") ||
      cmd.startsWith("MODE:") || cmd=="NEXT" || cmd=="CLEAR") last_direct=millis();
  if (cmd.startsWith("OTABEGIN:")) release_act();
  if (cmd == "PING") return "PONG:READY";

  if (cmd == "LIST") {
    String r = "LIST:";
    for (int i = 0; i < EXPR_COUNT; i++) { r += EXPR_NAMES[i]; r += ","; }
    r += "fish";
    return r;
  }

  if (cmd == "NEXT") {
    int idx = 0;
    for (int i = 0; i < EXPR_COUNT; i++)
      if (strcmp(EXPR_NAMES[i], cur_expr) == 0) { idx = i; break; }
    const char *n = EXPR_NAMES[(idx + 1) % EXPR_COUNT];
    set_expr(n);
    return String("OK:EXPR:") + n;
  }

  // 纯眼睛跟随模式：1=去掉嘴和腮红、加大视线幅度；0=恢复完整表情
  if (cmd.startsWith("EYESONLY:")) {
    int v = cmd.substring(9).toInt();
    eyes_only = (v != 0);
    face_mode();
    return String("OK:EYESONLY:") + (eyes_only ? "1" : "0");
  }

  if (cmd.startsWith("MODE:")) {
    String name = cmd.substring(5);
    set_scene(name.c_str());
    return "OK:MODE:" + name;
  }

  if (cmd.startsWith("EXPR:")) {
    String name = cmd.substring(5);
    if (strcmp(name.c_str(), "fish") == 0) { set_scene("fish"); return "OK:EXPR:fish"; }
    if (!expr_valid(name.c_str())) return "ERR:BAD_EXPR";
    set_expr(name.c_str());
    return "OK:EXPR:" + name;
  }

  // 视线：GAZE:x:y，x/y 为 -100..100
  if (cmd.startsWith("GAZE:")) {
    if (scene_fish || blank) face_mode();
    String arg = cmd.substring(5);
    if (arg == "CENTER") {
      gaze_tx = 0; gaze_ty = 0; gaze_circle = false;
      return "OK:GAZE:0:0";
    }
    if (arg == "CIRCLE") {
      gaze_circle = true;
      return "OK:GAZE:CIRCLE";
    }
    int c1 = arg.indexOf(':');
    if (c1 < 0) return "ERR:BAD_GAZE";
    int x = arg.substring(0, c1).toInt();
    int y = arg.substring(c1 + 1).toInt();
    if (x < -100) x = -100; if (x > 100) x = 100;
    if (y < -100) y = -100; if (y > 100) y = 100;
    gaze_tx = x; gaze_ty = y; gaze_circle = false;
    return "OK:GAZE:" + String(x) + ":" + String(y);
  }

  if (cmd.startsWith("BRIGHT:")) {
    int v = cmd.substring(7).toInt();
    if (v < 0) v = 0; if (v > 100) v = 100;
    cur_bright = v;
    if (!desk.quiet) Set_Backlight(v);
    return "OK:BRIGHT:" + String(v);
  }

  if (cmd == "STATUS") {
    String r = "STATUS:expr=" + String(cur_expr);
    r += ",bright=" + String(cur_bright);
    r += ",eyes=" + String(eyes_only ? 1 : 0);
    r += ",scene=" + String(scene_fish ? "fish" : "face");
    r += ",life=" + String(lively ? 1 : 0) + ",act=" + String((int)act);
    return r;
  }

  if (cmd == "PAIR") {
    btn_pair_action();
    return "OK:PAIR";
  }

  if (cmd == "CLEAR") {
    face_mode(); blank = true; gaze_circle = false;
    return "OK:CLEAR";
  }

  if (cmd == "SDINFO") {
    uint8_t ct = SD_MMC.cardType();
    if (ct == CARD_NONE) return "SD:NONE";
    return "SD:OK,type=" + String(ct) + "," + String((unsigned long)(SD_MMC.totalBytes() / 1024 / 1024)) + "MB";
  }


  // ---------- OTA 空中升级 ----------
  // 流程：OTABEGIN:size:md5 -> OTADATA:<hex> ×N -> OTAEND -> 自动切换并重启
  // 固件写进"备用"app 分区，MD5 不符则拒绝，绝不破坏当前正在运行的版本。
  if (cmd == "OTASTATUS") {
    String r = "OTASTATUS:active=" + String(ota_active ? 1 : 0);
    r += ",got=" + String(ota_got);
    r += ",size=" + String(ota_size);
    r += ",err=" + (ota_err.length() ? ota_err : String("none"));
    return r;
  }

  if (cmd == "OTACANCEL") {
    if (ota_active) { Update.abort(); ota_active = false; ota_got = 0; }
    ota_rxbuf = "";
    return "OK:OTACANCEL";
  }

  if (cmd.startsWith("OTABEGIN:")) {
    // 格式 OTABEGIN:<size>:<md5hex>:<chunk可选>
    String arg = cmd.substring(9);
    int c1 = arg.indexOf(':');
    if (c1 < 0) return "ERR:OTABEGIN:ARGS";
    size_t sz = (size_t)arg.substring(0, c1).toInt();
    String rest = arg.substring(c1 + 1);
    int c2 = rest.indexOf(':');
    String md5 = (c2 < 0) ? rest : rest.substring(0, c2);
    md5.trim();
    if (sz == 0 || sz > 3 * 1024 * 1024) return "ERR:OTABEGIN:SIZE";
    if (md5.length() != 32 || !ota_isHex(md5)) return "ERR:OTABEGIN:MD5";
    String format=c2<0?String(""):rest.substring(c2+1);
    bool packed=format.startsWith("Z3:");
    size_t original=packed?(size_t)format.substring(3).toInt():sz;
    if (original<1024 || original>3*1024*1024 || (packed && sz>=original)) return "ERR:OTABEGIN:SIZE";
    if (Update.isRunning()) Update.abort();
    ota_active=false;
    if (!ota_blocks.begin(original,packed)) return "ERR:OTABEGIN:MEM";
    ota_binary=packed || format=="B2";
    ota_err = "";
    ota_got = 0;
    ota_size = sz;
    ota_rxbuf = "";
    if (c2 >= 0) {
      size_t ck = (size_t)rest.substring(c2 + 1).toInt();
      if (ck >= 16 && ck <= 500) ota_chunk = ck;
    }
    strncpy(ota_md5, md5.c_str(), 32); ota_md5[32] = 0;
    if (!Update.begin(original)) {
      ota_err = String(Update.errorString());
      return "ERR:OTABEGIN:" + ota_err;
    }
    if (!Update.setMD5(ota_md5)) {
      Update.abort();
      ota_err = "SET_MD5_FAIL";
      return "ERR:OTABEGIN:" + ota_err;
    }
    ota_active = true;
    ota_last_rx = millis();
    return "OK:OTABEGIN:" + String(sz);
  }

  if (cmd.startsWith("OTADATA:")) {
    // 兼容带前缀的形式：把 hex 追加进缓冲再统一 flush
    if (!ota_active || ota_binary) return "ERR:OTADATA:NOT_BEGIN";
    ota_rxbuf += cmd.substring(8);
    return ota_flush();
  }

  if (cmd == "OTAEND") {
    if (!ota_active) return "ERR:OTAEND:NOT_BEGIN";
    // 冲刷最后不足一块的残余（不一定是 chunk 的整数倍）
    if (ota_rxbuf.length()) {
      String tail = ota_rxbuf;
      ota_rxbuf = "";
      if (tail.length() % 2 != 0) return "ERR:OTAEND:ODD_HEX";
      static uint8_t tailbuf[512];
      auto hb2 = [](char ch) -> int {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
        if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
        return -1;
      };
      size_t n = tail.length() / 2;
      if (n > sizeof(tailbuf)) return "ERR:OTAEND:TAIL_BIG";
      for (size_t i = 0; i < n; i++) {
        int hi = hb2(tail[2 * i]), lo = hb2(tail[2 * i + 1]);
        if (hi < 0 || lo < 0) return "ERR:OTAEND:BAD_HEX";
        tailbuf[i] = (uint8_t)((hi << 4) | lo);
      }
      size_t w = Update.write(tailbuf, n);
      ota_got += w;
    }
    if (ota_got != ota_size) return "ERR:OTAEND:SHORT:" + String(ota_got) + "/" + String(ota_size);
    if (!ota_blocks.complete()) return "ERR:OTAEND:BLOCKS";
    if (!Update.end(false)) {
      ota_err = String(Update.errorString());
      ota_active = false;
      return "ERR:OTAEND:" + ota_err;
    }
    ota_active = false;
    // 先回 OK 再重启：让调用方收到成功确认（延迟交给 loop）
    ota_reboot_pending = true;
    return "OK:OTAEND:REBOOTING";
  }

  return "ERR:UNKNOWN";
}

// ---------- BLE 回调 ----------
class BleServerCB : public BLEServerCallbacks {
  void onConnect(BLEServer *s) {
    bleSrv = s;
    bleConnected = true;
    ble_adv_due = false;
    Serial.println("BLE:CONNECTED");
  }
  void onDisconnect(BLEServer *s) {
    bleConnected = false;
    ble_adv_due = true;
    ble_adv_due_at = millis() + 300;   // 断开后等 300ms 再确认广播，避开蓝牙栈状态切换
    Serial.println("BLE:DISCONNECTED");
  }
};

// 一个 ATT 写入 = 一个队列元素。保留原始长度，二进制内允许出现换行和 NUL。
struct RxPacket { uint16_t len; uint8_t data[512]; };
static QueueHandle_t rx_queue;
class BleRxCB : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *ch) override {
    size_t n = ch->getLength();
    if (!n || n>512 || !rx_queue) return;
    RxPacket p;
    p.len = n;
    memcpy(p.data,ch->getData(),n);
    xQueueSend(rx_queue,&p,pdMS_TO_TICKS(30));
  }
};

// B2 帧 = 0xF2 + 24 位小端固件偏移 + 数据。乱序、重复帧一律丢弃，
// 主机按 OTASTATUS 中的真实写入量接着发，最终仍由 Update.end 核对整包。
static void drain_ble() {
  RxPacket p;
  for (int i=0; i<16 && rx_queue && xQueueReceive(rx_queue,&p,0)==pdTRUE; ++i) {
    if (p.data[0]==0xf2 || p.data[0]==0xf3) {
      if (!ota_active || !ota_binary || p.len<=4 || (p.data[0]==0xf3)!=ota_blocks.packed) continue;
      size_t offset=p.data[1] | (p.data[2]<<8) | (p.data[3]<<16);
      size_t len=p.len-4;
      if (offset!=ota_got || offset+len>ota_size) continue;
      ota_last_rx=millis();
      if (!ota_blocks.feed(p.data+4,len)) {
        ota_err=ota_blocks.packed?"BAD_BLOCK":String(Update.errorString());
        Update.abort(); ota_active=false;
      } else ota_got+=len;
      continue;
    }
    String cmd((char*)p.data,p.len);
    cmd.trim();
    if (cmd.length()==0) continue;
    String resp=exec_command(cmd);
    if (pBleTx && bleConnected) { pBleTx->setValue(resp.c_str()); pBleTx->notify(); }
    if (ota_reboot_pending) break;
  }
}

static void ble_init() {
  rx_queue=xQueueCreate(28,sizeof(RxPacket));
  if(!rx_queue)rx_queue=xQueueCreate(18,sizeof(RxPacket));
  if (!rx_queue) { Serial.println("ERR:BLE_QUEUE"); return; }
  BLEDevice::init(BLE_NAME);
  BLEDevice::setMTU(517);   // 请求最大 MTU，OTA 传固件更快（普通命令无影响）
  BLEServer *srv = BLEDevice::createServer();
  bleSrv = srv;
  srv->setCallbacks(new BleServerCB());
  BLEService *svc = srv->createService(BLE_SVC_UUID);
  pBleRx = svc->createCharacteristic(BLE_RX_UUID, BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR);
  pBleRx->setCallbacks(new BleRxCB());
  pBleTx = svc->createCharacteristic(BLE_TX_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  pBleTx->addDescriptor(new BLE2902());
  svc->start();
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(BLE_SVC_UUID);
  adv->setScanResponse(true);
  adv->setMinPreferred(0x06);
  adv->setMaxPreferred(0x12);
  // 广播间隔 20~30ms（单位 0.625ms），手机扫描时出现更快
  adv->setMinInterval(0x20);
  adv->setMaxInterval(0x30);
  BLEDevice::startAdvertising();
  Serial.println("BLE:ADVERTISING " + String(BLE_NAME));
}

// ---------- 按键联动：重开广播 / 让出连接 ----------
// 请求重新确认广播：只设标记，由 loop 统一处理。
// 绝不在按键/回调里 stop()+start()：该 BLE 库的 stop/start 是异步的，
// 连续按几次会出现 STOP 事件晚到、start 失败后广播被永久关死。
static void ble_request_adv(uint32_t delay_ms) {
  ble_adv_due = true;
  ble_adv_due_at = millis() + delay_ms;
}

// 确认广播处于开启状态：已经在广播就不动它；没在广播才补开
static void ble_ensure_advertising(const char *why) {
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  if (!adv) return;
  if (adv->isAdvertising()) {
    Serial.println(String("BLE:ADV_OK(") + why + ")");
    return;
  }
  adv->setMinInterval(0x20);
  adv->setMaxInterval(0x30);
  bool ok = adv->start();
  Serial.println(String("BLE:ADV_START(") + why + ") ok=" + (ok ? "1" : "0"));
}

static void btn_pair_action() {
  Serial.println("BTN:PAIR_KICK");
  bool linked = (bleSrv && bleConnected);
  if (linked) {
    // 断开当前连接（通常是电脑）；断线回调里会再安排一次广播确认
    bleSrv->disconnect(bleSrv->getConnId());
    ble_request_adv(500);
  } else {
    // 没连接：不 stop，只确认一下广播是否还开着
    ble_request_adv(50);
  }
  // 屏幕提示改为非阻塞：画一次，1.2 秒后由 loop 恢复原场景
  draw_pair_cue();
  pair_cue_active = true;
  pair_cue_start = millis();
}

// BOOT 键扫描：25ms 消抖；短按触发配对广播，长按 2.5s 软重启
static void poll_button() {
  static int raw_prev = HIGH;
  static int stable = HIGH;
  static unsigned long raw_since = 0;
  static unsigned long press_at = 0;
  static bool long_fired = false;
  unsigned long now = millis();
  int raw = digitalRead(0);            // LOW = 按下
  if (raw != raw_prev) { raw_prev = raw; raw_since = now; }
  if (now - raw_since >= 25 && raw != stable) {
    stable = raw;
    if (stable == LOW) {               // 按下
      press_at = now;
      long_fired = false;
      Serial.println("BTN:DOWN");
    } else {                           // 松开
      Serial.println("BTN:UP " + String(now - press_at) + "ms");
      if (!long_fired && !ota_active && now-press_at<2500) {
        if (now-press_at>=800) {
          desk.quiet=!desk.quiet;
          apply_dark();
          Serial.println(desk_state());
        } else btn_pair_action();
      }
    }
  }
  if (stable == LOW && !long_fired && now - press_at >= 2500) {
    long_fired = true;
    Serial.println("BTN:LONG_REBOOT");
    delay(30);
    ESP.restart();
  }
}

// ---------- 设置 ----------
void setup() {
  Serial.setRxBufferSize(4096);
  Serial.begin(BAUD);
  delay(200);

  pinMode(0, INPUT_PULLUP);   // 板载 BOOT 键（GPIO0），按下为低电平

  I2C_Init();
  TCA9554PWR_Init(0x00);
  Set_EXIO(EXIO_PIN8, Low);
  Backlight_Init();
  Set_Backlight(100);
  LCD_Init();
  delay(100);

  // 双缓冲直画：两块 PSRAM 帧缓冲，画后台、扫前台，flush_fb 里帧边界切换
  fb = LCD_GetFrameBufferAt(0);
  if (!fb) { Serial.println("ERR:FB_MEM"); return; }
  if (!LCD_GetFrameBufferAt(1)) Serial.println("WARN:FB_SINGLE");

  init_companion();
  SD_Init();
  Serial.print("SD:");
  Serial.println(SD_MMC.cardType() == CARD_NONE ? "NONE" : "OK");

  ble_init();

  if (!load_art()) Serial.println("ERR:ART");
  else cache_face();
  set_expr("happy");
  render_frame(millis());
  Serial.println("PONG:READY");
}

// ---------- 循环 ----------
void loop() {
  poll_button();

  // OTA 完成：等响应发出去后再重启，切换到新固件
  if (ota_reboot_pending) {
    static unsigned long t0 = 0;
    if (!t0) t0 = millis();
    if (millis() - t0 > 800) ESP.restart();
    delay(5);
    return;
  }

  unsigned long now = millis();

  // 广播确认：断线或按 BOOT 后由 loop 统一处理（不再 stop+start）
  if (ble_adv_due && !bleConnected && !ota_active && (long)(millis() - ble_adv_due_at) >= 0) {
    ble_adv_due = false;
    ble_ensure_advertising("kick");
  }
  // 广播兜底看门狗：只要没连接、不在 OTA，每 1.5 秒确认一次，广播没了就自动拉起来
  static unsigned long adv_watch_at = 0;
  if (!bleConnected && !ota_active && millis() - adv_watch_at >= 1500) {
    adv_watch_at = millis();
    BLEAdvertising *wadv = BLEDevice::getAdvertising();
    if (wadv && !wadv->isAdvertising()) {
      ble_ensure_advertising("watchdog");
    }
  }

  if (pair_cue_active && now - pair_cue_start >= 1200) {
    pair_cue_active = false;
    dirty = true;
  }
  if (ota_active && now - ota_last_rx > 15000) {
    Update.abort();
    ota_active = false;
    ota_rxbuf = "";
    ota_err = "ABORT_TIMEOUT";
    dirty = true;
    Serial.println("OTA:ABORT_TIMEOUT");
  }
  // 升级时也必须接收串口命令，否则第一个 OTABEGIN 之后就会永久等待。
  drain_ble();
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "FRAME" && fb && !ota_active) {
      // 仅供本地串口验收。present() 完成后 fb 指向已空闲的后台缓冲。
      uint16_t *front = LCD_GetFrameBufferAt(fb == LCD_GetFrameBufferAt(0) ? 1 : 0);
      if (!front) front = fb;
      Serial.println("FRAME:480:480:RGB565LE");
      Serial.write((const uint8_t *)front, SCR_W * SCR_H * 2);
      Serial.println();
    } else if (cmd.length()) Serial.println(exec_command(cmd));
  }
  companion_tick(millis());
  if (!ota_active && !pair_cue_active && !ota_reboot_pending) render_frame(millis());
  delay(1);
}
