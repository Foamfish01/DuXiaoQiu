# -*- coding: utf-8 -*-
"""
磁悬浮球桌宠 · 管理后端
网页上的操作发给球里的 ESP32。支持三种连接方式：

  蓝牙（主推）：python server.py --ble
      电脑蓝牙连 DeskPet，不占 WiFi、不断网。手机也能用 BLE 串口 App 直接控制。
  WiFi：python server.py --wifi
      电脑连球的热点 DeskPet，命令走 HTTP。（会断开电脑原来的 WiFi）
  串口：python server.py
      USB 线接 CH343 口，调试用。

打开浏览器访问 http://127.0.0.1:8000
"""
import argparse
import asyncio
import hashlib
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import zlib

import serial
from serial.tools import list_ports
from flask import Flask, jsonify, request, send_from_directory, Response

# 人脸追踪（可选依赖：没装 opencv 也能正常跑其它功能）
try:
    from face_tracker import FaceTracker
    HAS_TRACKER = True
except Exception as _e:
    HAS_TRACKER = False
    print(f"[提示] 人脸追踪不可用: {_e}")

from mouse_follower import MouseFollower
import voice
from desk import Desk
from agent_state import AgentState
from reminders import ReminderManager, KINDS as REMINDER_KINDS

# ---------- 配置 ----------
BAUD = 2000000
PEER_IP_DEFAULT = "192.168.4.1"
BLE_NAME = "DeskPet"
NUS_SVC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"   # 写命令
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"   # 收响应

app = Flask(__name__, static_folder="static")
lock = threading.Lock()

# 三选一：'ble' / 'wifi' / 'serial'
mode = 'serial'
ser = None
port_name = None
peer_ip = PEER_IP_DEFAULT
ble_device = None
ble_client = None
ble_rx = None
ble_tx = None
ble_loop = None
ble_thread = None
ble_resp = None
wifi_ok = False

expr_names = []
cur_expr = "?"
stat = {"last_error": ""}
# 板上真实状态缓存（连上/重连后通过 STATUS 命令同步一次，亮度/纯眼睛/场景以板子为准）
board_state = {"expr": "happy", "bright": 100, "eyes": 0, "life": True, "scene": "face"}

# ---------- OTA 空中升级状态 ----------
# ota_job: {running, done, total, pct, phase, msg, ok, error}
ota_job = {"running": False, "done": 0, "total": 0, "pct": 0,
           "phase": "idle", "msg": "", "ok": None, "error": ""}
ota_cancel = threading.Event()
OTA_CHUNK = 460          # 每块原始字节数（hex 后 920 字符，固件按此重组）
OTA_FW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firmware")
os.makedirs(OTA_FW_DIR, exist_ok=True)


# ---------- 视线归属：同一时刻只有一个“眼睛驱动” ----------
class Gate:
    """鼠标 / 人脸 / 状态灯 抢同一双眼睛，谁持锁谁说话，免得互相打架。"""
    def __init__(self):
        self.owner = None

    def take(self, name):
        self.owner = name

    def release(self, name):
        if self.owner == name:
            self.owner = None

    def allow(self, name):
        return self.owner == name


gate = Gate()
manual_gaze_t = 0.0        # 摇杆最后一次操作时间：5 秒没人动就把眼睛还回去
manual_gaze = {"x": 0, "y": 0}
last_gaze = {"x": 0, "y": 0, "circle": False}


def face_send(text):
    """人脸追踪发包：没拿到视线锁就不发，避免和鼠标/状态灯抢"""
    if text.startswith("GAZE") and not gate.allow("face"):
        return
    cmd(text)


# 摄像头：全局单例，独立预览 + 人脸追踪共用同一路，避免抢设备
try:
    from camera import Camera, list_cameras
    HAS_CAMERA = True
except Exception as _e:
    HAS_CAMERA = False
    print(f"[摄像头] 模块不可用: {_e}")
cam = Camera() if HAS_CAMERA else None

# 人脸追踪器：复用全局摄像头；send_fn 走统一 cmd 通道（BLE/WiFi/串口都行）
tracker = FaceTracker(face_send, cam=cam) if (HAS_TRACKER and cam) else (FaceTracker(face_send) if HAS_TRACKER else None)
mouse = MouseFollower(lambda t: cmd(t), allow_fn=lambda: gate.allow("mouse"))
agent = AgentState(lambda t: cmd(t), allow_fn=lambda: gate.allow("agent"))

# 自动重连守护：蓝牙掉线后自动重连，不用用户手动点按钮
auto_reconnect = True
# 用户主动断开（把蓝牙让给手机）：置 True 后自动重连暂停，直到手动点重连/切换通道
user_paused = False
_reconnecting = False
_reconnect_lock = threading.Lock()


def _agent_expr_changed(name):
    """状态灯自己换了脸，把「当前表情」记一下，网页才显示得对"""
    global cur_expr
    if name in expr_names:
        cur_expr = name
        board_state["expr"] = name
        board_state["scene"] = "face"


agent.on_expr = _agent_expr_changed


# ---------- 串口 ----------
def find_port(preferred=None):
    """找出板子的 USB 串口。排除蓝牙虚拟串口（BTHENUM），优先 CH343，其次 ESP32 原生 USB。"""
    allp = list(list_ports.comports())
    if preferred and any(p.device == preferred for p in allp):
        return preferred
    # 只认 CH343(VID 1A86)：这是能通信的下载口。ESP32 原生 USB(303A)默认不能当串口，排除；蓝牙串口也排除
    def is_board(p):
        hwid = (p.hwid or "").upper()
        desc = (p.description or "").lower()
        if "BTHENUM" in hwid or "蓝牙" in desc:   # 蓝牙虚拟串口，跳过
            return False
        return ("VID:PID=1A86" in hwid or "CH343" in desc or "USB-Enhanced-SERIAL" in desc)
    for p in allp:
        if is_board(p):
            return p.device
    return None   # 没找到 CH343：宁可不连，也别硬选一个不能用的口


def connect_serial(port):
    global ser, port_name
    with lock:
        if ser and ser.is_open:
            ser.close()
        ser = serial.Serial(port, BAUD, timeout=.2, write_timeout=3)
        ser.reset_input_buffer()
        port_name = port
    # 某些 CH343 打开时会复位。以实际握手为准，过滤 SD 卡等启动日志。
    for _ in range(3):
        if cmd_serial("PING", timeout=1).startswith("PONG:"):
            return
    disconnect_serial()
    raise RuntimeError("设备没有响应，请检查串口和供电")


def cmd_serial(text, timeout=3):
    if not ser or not ser.is_open:
        raise RuntimeError("串口未连接")
    with lock:
        ser.reset_input_buffer()
        ser.write((text + "\n").encode("ascii"))
        ser.flush()
        deadline = time.time() + timeout
        buf = ""
        while time.time() < deadline:
            line = ser.readline()
            if line:
                s = line.decode("utf-8", "replace").strip()
                if s.startswith("PONG:") and text != "PING":
                    continue
                if s.startswith(("OK:", "ERR:", "STATUS:", "LIST:", "PONG:", "OTASTATUS:", "OTACAPS:")):
                    return s
        return "(无响应)"


# ---------- WiFi（HTTP 命令） ----------
def http_get(path, timeout=2):
    with urllib.request.urlopen(f"http://{peer_ip}{path}", timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace").strip()


def cmd_wifi(text, timeout=3):
    global wifi_ok
    try:
        if text == "PING":
            http_get("/api/status", timeout); wifi_ok = True; return "PONG:READY"
        if text == "LIST":
            s = json.loads(http_get("/api/status", timeout)); wifi_ok = True
            return "LIST:" + ",".join(s.get("exprs", []))
        if text.startswith("EXPR:"):
            n = text[5:]
            http_get("/api/expr?name=" + urllib.parse.quote(n), timeout); wifi_ok = True
            return "OK:EXPR:" + n
        if text == "NEXT":
            http_get("/api/next", timeout); wifi_ok = True; return "OK:NEXT"
        if text.startswith("BRIGHT:"):
            v = int(text[7:])
            http_get(f"/api/brightness?v={v}", timeout); wifi_ok = True
            return "OK:BRIGHT:" + str(v)
        if text == "CLEAR":
            http_get("/api/clear", timeout); wifi_ok = True; return "OK:CLEAR"
        return "ERR:UNKNOWN"
    except Exception as e:
        wifi_ok = False
        return f"ERR:WIFI:{type(e).__name__}:{e}"


# ---------- BLE 蓝牙 ----------
async def _ble_scan_and_connect():
    """在后台事件循环里跑：先断开旧连接 -> 扫描 DeskPet -> 连接 -> 订阅通知"""
    from bleak import BleakScanner, BleakClient

    global ble_device, ble_client, ble_rx, ble_tx, ble_resp

    # 关键：重连前先断开旧连接，否则旧连接会占着板子导致新连接失败
    if ble_client:
        try:
            if ble_client.is_connected:
                await ble_client.disconnect()
            await asyncio.sleep(0.5)
            print("[蓝牙] 已断开旧连接")
        except Exception as e:
            print(f"[蓝牙] 断开旧连接时出错（忽略）: {e}")
    ble_client = None
    ble_rx = None
    ble_tx = None

    print("[蓝牙] 扫描中…")
    target = await BleakScanner.find_device_by_name(BLE_NAME, timeout=6)
    if not target:
        raise RuntimeError("未发现 DeskPet，请检查供电和手机蓝牙占用")

    ble_device = target
    print(f"[蓝牙] 找到 {target.name} [{target.address}]，连接中…")
    client = BleakClient(target)
    await client.connect(timeout=10)

    svc = client.services.get_service(NUS_SVC)
    if not svc:
        await client.disconnect()
        raise RuntimeError("没找到 Nordic UART 服务，固件可能不对")

    ble_rx = svc.get_characteristic(NUS_RX)
    ble_tx = svc.get_characteristic(NUS_TX)
    if not ble_rx or not ble_tx:
        await client.disconnect()
        raise RuntimeError("没找到 NUS 的 RX/TX 特征")

    replies = asyncio.Queue(maxsize=32)

    def on_notify(_sender, data):
        if not replies.full():
            replies.put_nowait(bytes(data).decode("utf-8", "replace").strip())

    try:
        await client.start_notify(ble_tx, on_notify)
    except Exception:
        await client.disconnect()
        raise
    ble_resp = replies
    ble_client = client
    print(f"[蓝牙] 已连接 {target.name}")


def _ble_loop_runner(loop):
    asyncio.set_event_loop(loop)
    loop.run_forever()


def connect_ble():
    global ble_loop, ble_thread
    # 复用已运行的事件循环，不要每次重连都新建（新建的循环会让旧 client 失效）
    if ble_loop is None or ble_loop.is_closed():
        ble_loop = asyncio.new_event_loop()
        ble_thread = threading.Thread(target=_ble_loop_runner, args=(ble_loop,), daemon=True)
        ble_thread.start()
    fut = asyncio.run_coroutine_threadsafe(_ble_scan_and_connect(), ble_loop)
    return fut.result(timeout=30)


async def _ble_disconnect_only():
    """只断开当前 BLE，不重连。切换通道时用来释放板子上的 BLE 连接。"""
    global ble_client, ble_rx, ble_tx
    if ble_client:
        try:
            if ble_client.is_connected:
                await ble_client.disconnect()
        except Exception as e:
            print(f"[蓝牙] 切换时断开出错（忽略）: {e}")
    ble_client = None
    ble_rx = None
    ble_tx = None


def disconnect_ble():
    if ble_loop and not ble_loop.is_closed():
        fut = asyncio.run_coroutine_threadsafe(_ble_disconnect_only(), ble_loop)
        try:
            fut.result(timeout=8)
        except Exception:
            pass


def disconnect_serial():
    global ser
    with lock:
        if ser and ser.is_open:
            try:
                ser.close()
            except Exception:
                pass
    ser = None


def switch_conn(target):
    """运行时切换连接方式：serial / ble。先释放旧通道再连新的，最后刷新表情列表。"""
    global mode, expr_names, cur_expr, stat, _reconnecting, user_paused
    user_paused = False
    if target not in ("serial", "ble"):
        raise RuntimeError("只支持串口和蓝牙两种连接方式")
    # 手动切换期间挡住自动重连，并等待正在进行的自动重连结束，避免两边同时抢板子
    _reconnecting = True
    _reconnect_lock.acquire()
    try:
        # 无论切到哪，先把两条旧通道都清干净，避免互相占用板子
        disconnect_ble()
        disconnect_serial()
        mode = target
        if target == "ble":
            connect_ble()
        else:
            p = find_port()
            if not p:
                raise RuntimeError("没找到 CH343 串口（检查 USB 线是否插在 CH343 那个口）")
            connect_serial(p)
        stat["last_error"] = ""
    finally:
        _reconnecting = False
        _reconnect_lock.release()
    # 连上后重新拉表情列表
    if connected():
        r = cmd("LIST")
        if r.startswith("LIST:"):
            fresh = [x for x in r[5:].split(",") if x]
            if fresh:
                expr_names = fresh
                if cur_expr not in expr_names:
                    cur_expr = expr_names[0]
        # 固件重连后 eyes_only 回到默认(完整脸)，跟随若还在跑就补发一次
        if (mouse.running or (tracker and tracker.running)):
            cmd("EYESONLY:1")
        refresh_board_state()
    return {"ok": connected(), "mode": mode,
            "device": (ble_device.address if mode == 'ble' and ble_device else port_name)}


# BLE 写-等响应必须串行：网页/状态灯/鼠标/提醒可能同时发命令，并发会把响应配错
_ble_lock = threading.Lock()


async def _ble_write(text, timeout=3):
    """在同一事件循环等待匹配的通知。限制消息长度，旧协议仅允许 hex 拆包。"""
    capacity = max(20, min(512, ble_client.mtu_size - 3))
    payload = text.encode("ascii")
    if len(payload) > capacity and not ota_is_hex(text):
        raise RuntimeError("蓝牙协商的 MTU 太小，请重新连接")
    prefix = text.split(":")[0]
    expected = {"PING": "PONG:", "LIST": "LIST:", "STATUS": "STATUS:",
                "OTASTATUS": "OTASTATUS:", "OTACAPS": "OTACAPS:",
                "NEXT": "OK:EXPR:"}.get(prefix, "OK:" + prefix)
    if ota_is_hex(text):
        expected = "OK:OTADATA:"
    while not ble_resp.empty():
        ble_resp.get_nowait()
    deadline = asyncio.get_running_loop().time() + timeout
    for i in range(0, len(payload), capacity):
        await ble_client.write_gatt_char(ble_rx, payload[i:i + capacity], response=True)
        while True:
            left = deadline - asyncio.get_running_loop().time()
            reply = await asyncio.wait_for(ble_resp.get(), timeout=left)
            if reply.startswith("ERR:"):
                return reply
            if reply.startswith(expected):
                break
    return reply


def run_ble(coro, timeout):
    future = asyncio.run_coroutine_threadsafe(coro, ble_loop)
    try:
        return future.result(timeout=timeout + 0.5)
    except Exception:
        future.cancel()
        raise


def cmd_ble(text, timeout=3):
    if not ble_client or not ble_client.is_connected:
        raise RuntimeError("蓝牙未连接")
    if not _ble_lock.acquire(timeout=max(0.5, timeout)):
        return "(忙)"
    try:
        return run_ble(_ble_write(text, timeout), timeout)
    finally:
        _ble_lock.release()


def pack_firmware(data):
    """Z3 线上格式为多组小端长度和独立 zlib 块，固件校验仍针对原始应用。"""
    wire = bytearray()
    for i in range(0, len(data), 16384):
        block = zlib.compress(data[i:i+16384], 5)
        wire.extend(len(block).to_bytes(2, "little"))
        wire.extend(block)
    return bytes(wire)


async def _binary_window(data, start, window, packed=False):
    """每批只等一次应用层确认。按板上偏移补发，不以本地写入成功代替刷写成功。"""
    fast = "write-without-response" in ble_rx.properties
    capacity = min(ble_client.mtu_size - 3, 495)
    if fast:
        capacity = min(capacity, ble_rx.max_write_without_response_size)
    size = capacity - 4
    if size < 16:
        raise RuntimeError("蓝牙可写长度不足")
    end = min(len(data), start + window * size)
    for pos in range(start, end, size):
        if ota_cancel.is_set():
            break
        frame = (b"\xf3" if packed else b"\xf2") + pos.to_bytes(3, "little") + data[pos:pos + size]
        await ble_client.write_gatt_char(ble_rx, frame, response=not fast)
    reply = await _ble_write("OTASTATUS", 6)
    if not reply.startswith("OTASTATUS:active=1,"):
        raise RuntimeError("板子停止写入 " + reply)
    fields = dict(part.split("=", 1) for part in reply[10:].split(","))
    got = int(fields["got"])
    if not start <= got <= end or int(fields["size"]) != len(data):
        raise RuntimeError("升级偏移量异常")
    return got, end



# ---------- 统一命令入口 ----------
FAKE_LOG = []


def fake_board(text):
    """--fake 模式：不接硬件也能把整套流程跑通（演示/调试用），只把命令记下来"""
    FAKE_LOG.append((round(time.time(), 2), text))
    if len(FAKE_LOG) > 300:
        del FAKE_LOG[:100]
    if text == "PING":
        return "PONG:READY"
    if text == "LIST":
        return "LIST:" + ",".join(DEFAULT_EXPRS) + ",fish"
    if text == "STATUS":
        return ("STATUS:expr=%s,bright=%d,eyes=%d,scene=%s" %
                (cur_expr if cur_expr in DEFAULT_EXPRS else "happy",
                 board_state["bright"], 1 if board_state["eyes"] else 0, board_state["scene"]))
    if text.startswith("EXPR:") or text.startswith("BRIGHT:") or text.startswith("MODE:"):
        return "OK:" + text
    if text.startswith("GAZE:"):
        return "OK:" + text
    if text == "NEXT":
        return "OK:EXPR:neutral"
    # OTA 模拟：让推送流程能在 fake 模式跑通验证
    if text.startswith("OTABEGIN:"):
        return "OK:OTABEGIN:" + text.split(":")[1]
    if text == "OTAEND":
        return "OK:OTAEND:REBOOTING"
    if text == "OTACANCEL" or text == "OTASTATUS":
        return "OK:" + text
    if ota_is_hex(text):
        return "OK:OTADATA:0/0"
    return "OK:" + text.split(":")[0]


def cmd(text, timeout=3):
    global cur_expr
    resp = _send_cmd(text, timeout)
    if resp.startswith("OK:"):
        if text == "GAZE:CIRCLE":
            last_gaze["circle"] = True
        elif text in ("GAZE:CENTER", "MODE:fish", "EXPR:fish"):
            last_gaze.update(x=0, y=0, circle=False)
        elif text.startswith("GAZE:"):
            _, x, y = text.split(":")
            last_gaze.update(x=int(x), y=int(y), circle=False)
        elif text.startswith(("MODE:", "EXPR:")):
            last_gaze["circle"] = False
    if resp.startswith("OK:") and text.startswith(("GAZE:", "EYESONLY:")):
        if text.startswith("EYESONLY:"):
            board_state["eyes"] = int(text.endswith(":1"))
        if board_state["scene"] == "fish":
            board_state.update(scene="face", expr=board_state.get("last_face", "happy"))
            cur_expr = board_state["expr"]
    elif resp.startswith("OK:") and text.startswith(("EXPR:", "MODE:")):
        if text == "MODE:face":
            board_state["last_face"] = "happy"
        elif text.startswith("EXPR:") and text != "EXPR:fish":
            board_state["last_face"] = text[5:]
    return resp


def _send_cmd(text, timeout=3):
    # OTA 升级期间：只放行 OTA 命令，其余一律挡掉，避免人脸/鼠标/重连守护
    # 在这几分钟里抢发命令，打断固件接收。
    if ota_job["running"] and not (text.startswith("OTA") or ota_is_hex(text)):
        return "(OTA_BUSY)"
    if mode == 'fake':
        return fake_board(text)
    if mode == 'ble':
        return cmd_ble(text, timeout)
    if mode == 'wifi':
        return cmd_wifi(text, timeout)
    return cmd_serial(text, timeout)


def ota_is_hex(text):
    """纯十六进制串 = OTA 固件数据块（不带冒号的命令都当数据）"""
    return len(text) > 0 and all(c in "0123456789abcdefABCDEF" for c in text)


def connected():
    if mode == 'fake':
        return not user_paused
    if mode == 'ble':
        return bool(ble_client and ble_client.is_connected)
    if mode == 'wifi':
        return wifi_ok
    return bool(ser and ser.is_open)


# ---------- 板子状态同步 ----------
def parse_board_status(resp):
    """解析固件 STATUS:expr=happy,bright=80,eyes=1,scene=face"""
    if not isinstance(resp, str) or not resp.startswith("STATUS:"):
        return None
    out = {}
    for part in resp[7:].split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def refresh_board_state():
    """连上/重连后拉一次板子真实状态（亮度/纯眼睛/场景/表情），网页滑条才能对得上。"""
    global cur_expr
    if not connected():
        return board_state
    try:
        d = parse_board_status(cmd("STATUS"))
    except Exception:
        d = None
    if not d:
        return board_state
    expr = d.get("expr", board_state["expr"])
    if expr in expr_names or expr in DEFAULT_EXPRS or expr == "fish":
        cur_expr = expr
        board_state["expr"] = expr
        if expr != "fish":
            board_state["last_face"] = expr
    try:
        board_state["bright"] = max(0, min(100, int(d.get("bright", board_state["bright"]))))
    except Exception:
        pass
    board_state["life"] = d.get("life", "1") == "1"
    board_state["eyes"] = 1 if str(d.get("eyes", "0")) == "1" else 0
    board_state["scene"] = "fish" if d.get("scene") == "fish" else "face"
    try:
        agent.clear_error()   # 连接已恢复，清掉断线时留下的“蓝牙未连接”提示
    except Exception:
        pass
    return board_state


# ---------- OTA 固件推送 ----------
def ota_set(phase="", msg="", **kw):
    ota_job.update(kw)
    if phase:
        ota_job["phase"] = phase
    if msg:
        ota_job["msg"] = msg
    print(f"[OTA] {ota_job['phase']}: {ota_job['msg']} ({ota_job['pct']}%)")


def ota_push_worker(path, rewrite=False):
    check_start = time.monotonic()
    try:
        with open(path, "rb") as f:
            data = f.read(3 * 1024 * 1024 + 1)
        size = len(data)
        md5 = hashlib.md5(data).hexdigest()
        if not valid_image(data):
            raise RuntimeError("固件格式错误，请重新上传应用镜像")
        if not connected():
            raise RuntimeError("设备未连接")
        binary = mode == "ble" and cmd("OTACAPS") == "OTACAPS:B2"
        meta = cmd("OTAMETA", timeout=5) if binary or mode == "serial" else ""
        supports_pack = meta.startswith("OK:OTAMETA:Z3:")
        if supports_pack and not rewrite and meta.rsplit(":", 1)[-1].lower() == md5:
            ota_set("done", "与设备固件一致，已跳过写入和重启", running=False, ok=True,
                    pct=100, done=0, total=0, original=size, protocol="一致性检查", skipped=True,
                    elapsed=round(time.monotonic()-check_start, 1))
            return
        original = size
        packed = False
        if binary and supports_pack:
            candidate = pack_firmware(data)
            if len(candidate) < size:
                data = candidate
                size = len(data)
                packed = True
        if ota_cancel.is_set():
            raise InterruptedError("已取消升级")
        protocol = ("蓝牙压缩 Z3" if packed else "蓝牙二进制 B2" if binary else
                    "串口" if mode == "serial" else "兼容模式")
        ota_set("begin", "正在准备写入", total=size, original=original, protocol=protocol,
                saved=original-size)
        chunk = f"Z3:{original}" if packed else "B2" if binary else OTA_CHUNK
        reply = cmd(f"OTABEGIN:{size}:{md5}:{chunk}", timeout=10)
        if not reply.startswith("OK:OTABEGIN:"):
            raise RuntimeError("启动升级失败 " + reply)

        started = last = time.monotonic()
        maximum = 20 if packed else 12
        offset, stalled, window = 0, 0, maximum
        while offset < size:
            if ota_cancel.is_set():
                raise InterruptedError("已取消升级")
            if binary:
                with _ble_lock:
                    got, end = run_ble(_binary_window(data, offset, window, packed), 15)
                stalled = stalled + 1 if got == offset else 0
                if stalled >= 4:
                    raise RuntimeError("设备连续四次没有确认写入，请靠近设备后重试")
                window = min(maximum, window + 1) if got == end else max(1, window // 2)
                offset = got
            else:
                block = data[offset:offset + OTA_CHUNK]
                reply = cmd(block.hex(), timeout=10)
                if not reply.startswith("OK:OTADATA"):
                    raise RuntimeError(f"第 {offset} 字节写入失败 {reply}")
                offset += len(block)
            now = time.monotonic()
            if now - last >= .25 or offset == size:
                rate = offset / max(.001, now - started)
                ota_job.update(phase="uploading", msg="正在写入备用分区", done=offset,
                               pct=min(99, offset * 100 // size), speed=round(rate/1024, 1),
                               eta=round((size-offset)/rate) if rate else None)
                last = now
        if ota_cancel.is_set():
            raise InterruptedError("已取消升级")
        ota_set("checking", "正在校验固件")
        reply = cmd("OTAEND", timeout=20)
        if not reply.startswith("OK:OTAEND"):
            raise RuntimeError("校验失败 " + reply)
        ota_set("done", "校验通过，设备正在重启", running=False, ok=True, pct=100,
                done=size, elapsed=round(time.monotonic() - started, 1))
    except Exception as exc:
        try:
            if connected():
                cmd("OTACANCEL", timeout=5)
        except Exception:
            pass
        cancelled = isinstance(exc, InterruptedError) and ota_cancel.is_set()
        reason = str(exc) or type(exc).__name__
        ota_set("cancelled" if cancelled else "error", reason,
                running=False, ok=False, error="" if cancelled else reason)


ota_lock = threading.Lock()


def valid_image(data):
    # ESP 镜像头、S3 芯片 ID、第一段的 app 描述符。拒绝误选 bootloader / merged。
    return (1024 <= len(data) <= 3 * 1024 * 1024 and data[0] == 0xe9
            and int.from_bytes(data[12:14], "little") == 9
            and data[32:36] == bytes.fromhex("3254cdab"))


def ota_start(path, rewrite=False, expected=None):
    with ota_lock:
        if ota_job["running"]:
            return {"ok": False, "error": "已有升级在进行中"}
        # Keep the upload and its confirmation tied together across browser tabs.
        if expected is not None:
            with open(path, "rb") as image:
                actual = hashlib.md5(image.read(3 * 1024 * 1024 + 1)).hexdigest()
            if expected != actual:
                return {"ok": False, "error": "等待升级的文件已更换，请重新上传并核对"}
        ota_cancel.clear()
        ota_job.update(running=True, done=0, total=0, original=0, saved=0, skipped=False,
                       pct=0, ok=None, error="", speed=0,
                       phase="begin", msg="正在连接设备", eta=None, elapsed=None, protocol="")
        threading.Thread(target=ota_push_worker, args=(path, rewrite), daemon=True).start()
        return {"ok": True}



# ---------- HTTP 路由 ----------
def desk_link():
    if not connected() or mode not in ("ble", "serial", "fake"):
        return None
    if mode == "fake":
        return mode
    return (mode, id(ble_client if mode == "ble" else ser))


desk = Desk(cmd, desk_link, lambda: ota_job["running"] or _reconnecting)
desk.register(app)
voice.register(app, cmd, connected)


@app.post("/api/life/<int:on>")
def api_life(on):
    if on not in (0, 1) or not connected():
        return jsonify(ok=False, error="请先连接桌宠"), 409
    if not str(cmd(f"LIFE:{on}")).startswith("OK:LIFE"):
        return jsonify(ok=False, error="请检查固件版本"), 409
    board_state["life"] = bool(on)
    return jsonify(ok=True)


@app.before_request
def protect_controls():
    global _reminder_gen
    if request.method != "POST":
        return
    origin = request.headers.get("Origin")
    if origin and origin != request.host_url.rstrip("/"):
        return jsonify(ok=False, error="请从本机控制台操作"), 403
    if request.path in ("/api/voice/speak", "/api/voice/transcribe") and desk.quiet():
        return jsonify(ok=False, error="安静模式已暂停语音"), 409
    if ota_job["running"] and request.path != "/api/ota/cancel":
        return jsonify(ok=False, error="升级期间暂停其他控制"), 409
    if request.path.startswith(("/api/expr/", "/api/scene/", "/api/next", "/api/eyes/", "/api/mouse/start", "/api/track/start", "/api/agent/state", "/api/gaze/")):
        with _reminder_lock:
            _reminder_gen += 1
    if request.path.startswith(("/api/expr/", "/api/brightness/", "/api/gaze/", "/api/scene/", "/api/next", "/api/eyes/")) and not connected():
        return jsonify(ok=False, error="请先连接桌宠"), 409


@app.route("/")
def index():
    return send_from_directory(".", "index.html")


@app.route("/api/status")
def api_status():
    # 状态灯自动回待机后，把视线归属也释放掉
    if gate.owner == "agent" and agent.state == "idle":
        gate.release("agent")
    # 当前视线：谁持锁听谁的，网页预览直接用这个数
    gx, gy = last_gaze["x"], last_gaze["y"]
    if gate.owner == "mouse":
        gx, gy = mouse.gx, mouse.gy
    elif gate.owner == "face" and tracker:
        gx, gy = tracker.gx, tracker.gy
    elif gate.owner == "agent":
        gx, gy = agent.gx, agent.gy
    elif gate.owner == "manual":
        gx, gy = manual_gaze["x"], manual_gaze["y"]

    return jsonify({
        "mode": mode,
        "desk": desk.status(viewed=True),
        "device": (ble_device.address if mode == 'ble' and ble_device else
                   peer_ip if mode == 'wifi' else port_name),
        "connected": connected(),
        "expr": cur_expr,
        "exprs": expr_names,
        "last_error": stat["last_error"],
        "auto_reconnect": auto_reconnect,
        "paused": user_paused,
        "camera": cam.status() if cam else None,
        "tracker": tracker.status() if tracker else None,
        "mouse": mouse.status(),
        "agent": agent.status(),
        "gaze": {"x": int(gx), "y": int(gy), "owner": gate.owner, "circle": last_gaze["circle"]},
        "ota": dict(ota_job),
        "brightness": board_state["bright"],
        "scene": board_state["scene"],
        "eyes_only": board_state["eyes"],
        "life": board_state["life"],
        "reminders": reminders.status(),
    })


def stop_follow():
    if mouse.running:
        mouse.stop(recenter=False)
    if tracker and tracker.running:
        tracker.stop(recenter=False)
    gate.owner = None


@app.route("/api/eyes/<int:on>", methods=["POST"])
def api_eyes(on):
    stop_follow()
    r = cmd(f"EYESONLY:{int(bool(on))}")
    return jsonify(ok=r.startswith("OK"), resp=r)


@app.route("/api/expr/<name>", methods=["POST"])
def api_expr(name):
    global cur_expr
    if name not in expr_names:
        return jsonify({"ok": False, "error": "未知表情"}), 400
    # 手动换表情 = 退出状态灯，但别把刚点的这张脸改回中性
    agent.set_state("idle", touch_expr=False)
    stop_follow()
    if board_state["eyes"]:
        cmd("EYESONLY:0")
    r = cmd("EXPR:" + name)
    if r.startswith("OK"):
        cur_expr = name
        board_state["expr"] = name
        board_state["scene"] = "fish" if name == "fish" else "face"
        if name == "fish":
            board_state["eyes"] = 0
    stat["last_error"] = "" if r.startswith("OK") else r
    return jsonify({"ok": r.startswith("OK"), "expr": name, "resp": r})


@app.route("/api/next", methods=["POST"])
def api_next():
    global cur_expr
    if not expr_names:
        return jsonify({"ok": False, "error": "表情列表为空"}), 400
    i = expr_names.index(cur_expr) if cur_expr in expr_names else -1
    return api_expr(expr_names[(i + 1) % len(expr_names)])


@app.route("/api/brightness/<int:v>", methods=["POST"])
def api_brightness(v):
    v = max(0, min(100, v))
    r = cmd(f"BRIGHT:{v}")
    if r.startswith("OK"):
        agent.set_base_bright(v)
        board_state["bright"] = v
    return jsonify({"ok": r.startswith("OK"), "value": v, "resp": r})


@app.route("/api/reconnect", methods=["POST"])
def api_reconnect():
    global peer_ip, expr_names, cur_expr, _reconnecting, user_paused
    data = request.get_json(silent=True) or {}
    user_paused = False          # 手动重连 = 恢复自动重连
    # 和自动重连互斥：手动重连也要拿锁，否则两边同时连会 500
    _reconnecting = True
    _reconnect_lock.acquire()
    try:
        if mode == 'fake':
            return jsonify(ok=True, device="演示")
        if mode == 'ble':
            connect_ble()
            # 重连后重新拉取表情列表，避免列表停留在旧的默认值
            r = cmd("LIST")
            if r.startswith("LIST:"):
                fresh = [x for x in r[5:].split(",") if x]
                if fresh:
                    expr_names = fresh
                    if cur_expr not in expr_names:
                        cur_expr = expr_names[0]
            stat["last_error"] = ""
            refresh_board_state()
            return jsonify({"ok": True, "device": ble_device.address if ble_device else None})
        if mode == 'wifi':
            peer_ip = data.get("peer") or peer_ip
            return jsonify({"ok": cmd("PING").startswith("PONG"), "peer": peer_ip})
        connect_serial(data.get("port") or port_name)
        _refresh_expr_list()
        refresh_board_state()
        return jsonify({"ok": True, "port": port_name})
    except Exception as e:
        stat["last_error"] = str(e)
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        _reconnecting = False
        _reconnect_lock.release()


@app.route("/api/connect/<target>", methods=["POST"])
def api_connect(target):
    """切换连接方式：/api/connect/serial 或 /api/connect/ble"""
    try:
        return jsonify(switch_conn(target))
    except Exception as e:
        stat["last_error"] = str(e)
        return jsonify({"ok": False, "error": str(e), "mode": mode}), 500


@app.route("/api/autoreconnect/<int:on>", methods=["POST"])
def api_autoreconnect(on):
    """开关蓝牙自动重连：1 开 / 0 关"""
    global auto_reconnect, user_paused
    auto_reconnect = bool(on)
    if on:
        user_paused = False      # 重新打开自动重连 = 恢复连接
    return jsonify({"ok": True, "auto_reconnect": auto_reconnect, "paused": user_paused})


@app.route("/api/disconnect", methods=["POST"])
def api_disconnect():
    """用户主动断开（把蓝牙让给手机）：关掉当前连接并暂停自动重连，防止两边互相抢。"""
    global user_paused, _reconnecting
    user_paused = True
    got = _reconnect_lock.acquire(timeout=12)   # 等正在进行的自动重连收手
    try:
        if mode == 'fake':
            pass
        else:
            disconnect_ble()
            disconnect_serial()
        stat["last_error"] = ""
    except Exception as e:
        stat["last_error"] = f"断开时出错：{e}"
    finally:
        if got:
            _reconnect_lock.release()
    # 断完后让状态灯/提醒/跟随都别再去发包（它们会自动跳过未连接的球）
    return jsonify({"ok": True, "paused": True, "connected": connected()})


# ---------- 摄像头（独立预览 / 拍照） ----------
@app.route("/api/camera/devices")
def api_camera_devices():
    if not cam:
        return jsonify({"ok": False, "error": "摄像头模块不可用", "devices": []})
    try:
        return jsonify({"ok": True, "devices": list_cameras()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "devices": []})


@app.route("/api/camera/start", methods=["POST"])
def api_camera_start():
    if not cam:
        return jsonify({"ok": False, "error": "摄像头模块不可用"}), 400
    data = request.get_json(silent=True) or {}
    index = data.get("index")
    try:
        ok, msg = cam.start(index)
        return jsonify({"ok": ok, "msg": msg, "status": cam.status()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/camera/stop", methods=["POST"])
def api_camera_stop():
    if not cam:
        return jsonify({"ok": False}), 400
    # 追踪还在跑就先停追踪，否则追踪会拿不到帧
    if tracker and tracker.running:
        tracker.stop(recenter=False)
        gate.release("face")
        if connected():
            cmd("EYESONLY:0")
    ok, msg = cam.stop()
    return jsonify({"ok": ok, "msg": msg, "status": cam.status()})


@app.route("/api/camera/frame")
def api_camera_frame():
    """独立摄像头预览：MJPEG 单帧，网页 <img> 轮询"""
    if not cam or not cam.running:
        return Response(status=204)
    jpg = cam.snapshot()
    if not jpg:
        return Response(status=204)
    return Response(jpg, mimetype="image/jpeg")


@app.route("/api/camera/photo", methods=["POST"])
def api_camera_photo():
    if not cam or not cam.running:
        return jsonify({"ok": False, "error": "摄像头未开启"}), 400
    path, msg = cam.photo()
    return jsonify({"ok": path is not None, "msg": msg,
                    "path": path, "name": os.path.basename(path) if path else None})


# ---------- 人脸追踪 ----------
@app.route("/api/track/start", methods=["POST"])
def api_track_start():
    if not tracker:
        return jsonify({"ok": False, "error": "未安装 opencv-python"}), 400
    if not connected():
        return jsonify({"ok": False, "error": "板子未连接，先点重新连接"}), 400
    try:
        r = cmd("GAZE:CENTER")  # 开启前先让眼神归位
        if mouse.running:
            mouse.stop(recenter=False)
        gate.take("face")
        ok, msg = tracker.start()
        if not ok:
            gate.release("face")
        if ok:
            # 人脸跟随 = 纯眼睛模式（固件去掉嘴/腮红、加大视线幅度）
            cmd("EYESONLY:1")
        return jsonify({"ok": ok, "msg": msg, "resp": r})
    except Exception as e:
        gate.release("face")
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/track/stop", methods=["POST"])
def api_track_stop():
    if not tracker:
        return jsonify({"ok": False, "error": "未安装 opencv-python"}), 400
    ok, msg = tracker.stop(recenter=True)
    gate.release("face")
    # 若鼠标跟随还没接管，就恢复完整表情（嘴+腮红）
    if not mouse.running:
        cmd("EYESONLY:0")
    return jsonify({"ok": ok, "msg": msg})


@app.route("/api/track/sens/<float:v>", methods=["POST"])
def api_track_sens(v):
    if not tracker:
        return jsonify({"ok": False}), 400
    ok, sens = tracker.set_sens(v)
    return jsonify({"ok": ok, "sens": sens})


@app.route("/api/track/frame")
def api_track_frame():
    """摄像头实时预览（MJPEG 单帧，网页用 <img> 轮询）"""
    if not tracker:
        return Response(status=404)
    jpg = tracker.snapshot()
    if not jpg:
        return Response(status=204)
    return Response(jpg, mimetype="image/jpeg")


@app.route("/api/gaze/<x>/<y>", methods=["POST"])
def api_gaze(x, y):
    """手动控制视线，x/y -100..100（摇杆用；5 秒没人动就还给鼠标/状态灯）

    注意：路由不能用 <int:x>，Flask 的 int 转换器不认负号，往左上推会 404。
    """
    global manual_gaze_t
    try:
        x = max(-100, min(100, int(x)))
        y = max(-100, min(100, int(y)))
    except ValueError:
        return jsonify({"ok": False, "error": "x/y 要是整数"}), 400
    gate.take("manual")
    manual_gaze_t = time.time()
    manual_gaze["x"], manual_gaze["y"] = x, y
    r = cmd(f"GAZE:{x}:{y}")
    return jsonify({"ok": r.startswith("OK"), "x": x, "y": y, "resp": r})


@app.route("/api/gaze/circle", methods=["POST"])
def api_gaze_circle():
    global manual_gaze_t
    gate.take("manual")
    manual_gaze_t = time.time()
    r = cmd("GAZE:CIRCLE")
    return jsonify({"ok": r.startswith("OK"), "resp": r})


# ---------- 任务状态灯 ----------
@app.route("/api/agent/state", methods=["POST"])
def api_agent_state():
    data = request.get_json(silent=True) or {}
    state = (data.get("state") or request.args.get("state") or "").strip()
    label = data.get("label") or request.args.get("label") or ""
    if not connected():
        return jsonify({"ok": False, "error": "板子未连接，先点重新连接"}), 400
    ok, msg = agent.set_state(state, label)
    if ok:
        if state == "idle":
            gate.release("agent")
        elif gate.owner is None:      # 没人占着眼睛，就让状态灯来演
            gate.take("agent")
    return (jsonify({"ok": ok, "state": agent.state, "name": msg}) if ok
            else (jsonify({"ok": False, "error": msg}), 400))


@app.route("/api/agent/status")
def api_agent_status():
    return jsonify(agent.status())


@app.route("/api/fake/log")
def api_fake_log():
    """--fake 模式下，看看到底发了哪些命令（验证功能用）"""
    if mode != 'fake':
        return jsonify({"ok": False, "error": "不是 fake 模式"}), 400
    return jsonify({"ok": True, "count": len(FAKE_LOG),
                    "items": [{"t": t, "cmd": c} for t, c in FAKE_LOG[-40:]]})


# ---------- OTA 固件升级 ----------
@app.route("/api/ota/status")
def api_ota_status():
    return jsonify(dict(ota_job))


@app.route("/api/ota/upload", methods=["POST"])
def api_ota_upload():
    """上传 bin 固件文件，保存到服务器待推送。"""
    if ota_job["running"]:
        return jsonify({"ok": False, "error": "已有升级在进行中"}), 409
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "没有选择文件"}), 400
    if not f.filename.lower().endswith(".bin"):
        return jsonify({"ok": False, "error": "请选择 .bin 固件文件"}), 400
    data = f.read(3 * 1024 * 1024 + 1)
    if not valid_image(data):
        return jsonify({"ok": False, "error": "请选择 ESP32-S3 应用固件（最多 3 MB），不能使用合并镜像或引导程序"}), 400
    path = os.path.join(OTA_FW_DIR, "DeskPetFirmware.ino.bin")
    with ota_lock:
        if ota_job["running"]:
            return jsonify(ok=False, error="升级正在进行"), 409
        with open(path + ".tmp", "wb") as out:
            out.write(data)
        os.replace(path + ".tmp", path)
    md5 = hashlib.md5(data).hexdigest()
    return jsonify({"ok": True, "size": len(data), "md5": md5,
                    "path": path, "filename": f.filename})


@app.route("/api/ota/start", methods=["POST"])
def api_ota_start():
    if not connected():
        return jsonify({"ok": False, "error": "板子未连接，请先点蓝牙连接"}), 400
    path = os.path.join(OTA_FW_DIR, "DeskPetFirmware.ino.bin")
    if not os.path.exists(path):
        return jsonify({"ok": False, "error": "请先上传固件文件"}), 400
    data = request.get_json(silent=True)
    rewrite = isinstance(data, dict) and data.get("rewrite") is True
    digest = data["md5"] if isinstance(data, dict) and "md5" in data else None
    if isinstance(data, dict) and "md5" in data and (
            not isinstance(digest, str) or len(digest) != 32 or not ota_is_hex(digest)):
        return jsonify(ok=False, error="请重新上传固件再试"), 400
    return jsonify(ota_start(path, rewrite, digest.lower() if digest else None))


@app.route("/api/ota/cancel", methods=["POST"])
def api_ota_cancel():
    if not ota_job["running"]:
        return jsonify({"ok": False, "error": "当前没有进行中的升级"})
    if ota_job["phase"] == "checking":
        return jsonify(ok=False, error="固件已写完，正在校验"), 409
    ota_cancel.set()
    return jsonify({"ok": True, "msg": "正在取消…"})


# ---------- 眼睛盯鼠标 ----------
@app.route("/api/mouse/start", methods=["POST"])
def api_mouse_start():
    if not connected():
        return jsonify({"ok": False, "error": "板子未连接，先点重新连接"}), 400
    if tracker and tracker.running:
        tracker.stop(recenter=False)
    gate.take("mouse")
    ok, msg = mouse.start()
    if not ok:
        gate.release("mouse")
    if ok:
        # 鼠标跟随 = 纯眼睛模式（固件去掉嘴/腮红、加大视线幅度）
        cmd("EYESONLY:1")
    return jsonify({"ok": ok, "msg": msg, "error": mouse.error})


@app.route("/api/mouse/stop", methods=["POST"])
def api_mouse_stop():
    ok, msg = mouse.stop(recenter=True)
    gate.release("mouse")
    # 若人脸跟随还没接管，就恢复完整表情（嘴+腮红）
    if not (tracker and tracker.running):
        cmd("EYESONLY:0")
    return jsonify({"ok": ok, "msg": msg})


@app.route("/api/mouse/gain/<float:v>", methods=["POST"])
def api_mouse_gain(v):
    return jsonify({"ok": True, "gain": mouse.set_gain(v)})


@app.route("/api/scene/<name>", methods=["POST"])
def api_scene(name):
    global cur_expr
    if name not in ("fish", "face"):
        return jsonify({"ok": False, "error": "未知场景"}), 400
    stop_follow()
    agent.set_state("idle", touch_expr=False)
    r = cmd("MODE:" + name)
    if r.startswith("OK"):
        if name == "fish":
            cur_expr = "fish"
            board_state["expr"] = "fish"
            board_state["scene"] = "fish"
            board_state["eyes"] = 0
        else:
            cur_expr = "happy"
            board_state["expr"] = "happy"
            board_state["scene"] = "face"
            board_state["eyes"] = 0
    return jsonify({"ok": r.startswith("OK"), "scene": name, "resp": r})


# ---------- 健康提醒（久坐 / 喝水） ----------
# 到点后：先让球切回完整表情模式 -> 显示提醒表情 -> 15 秒后恢复原来的画面（鱼缸/纯眼睛/表情）
REMINDER_VIEW = {
    "sit":   {"expr": "stretch", "fallback": "sleep"},
    "water": {"expr": "drink",   "fallback": "love"},
}
_reminder_lock = threading.Lock()
_reminder_gen = 0
REMINDER_HOLD = 15.0


def _restore_after_reminder(prev, gen):
    global cur_expr
    time.sleep(REMINDER_HOLD)
    with _reminder_lock:
        if gen != _reminder_gen:
            return          # 期间又触发了新的提醒，让新的那个负责恢复
    if not connected() or cur_expr not in ("stretch", "drink", "sleep", "love"):
        return
    try:
        if prev.get("scene") == "fish":
            if cmd("MODE:fish").startswith("OK"):
                cur_expr = "fish"
                board_state.update({"expr": "fish", "scene": "fish", "eyes": 0})
            return
        pe = prev.get("expr") or "happy"
        if pe in ("fish", "?"):
            pe = "happy"
        if cmd("EXPR:" + pe).startswith("OK"):
            cur_expr = pe
            board_state["expr"] = pe
            board_state["scene"] = "face"
        if prev.get("eyes"):
            cmd("EYESONLY:1")
            board_state["eyes"] = 1

    except Exception as e:
        print(f"[提醒] 恢复画面失败: {e}")


def _reminder_trigger(kind):
    global cur_expr, _reminder_gen
    cfg = REMINDER_VIEW.get(kind)
    if not cfg or _reminder_hold() or desk.status()["p"] or desk.status()["clock"]:
        return
    print(f"[提醒] 触发 {kind}（{REMINDER_KINDS[kind]['name']}）")
    if not connected():
        return
    try:
        prev = dict(refresh_board_state())
        with _reminder_lock:
            _reminder_gen += 1
            gen = _reminder_gen
        cmd("EYESONLY:0")          # 退出纯眼睛模式，提醒表情的嘴和腮红才显示
        r = cmd("EXPR:" + cfg["expr"])
        used = None
        if isinstance(r, str) and r.startswith("OK"):
            used = cfg["expr"]
        else:
            # 旧固件没有新表情时退回已有表情，提醒照样生效
            r = cmd("EXPR:" + cfg["fallback"])
            if isinstance(r, str) and r.startswith("OK"):
                used = cfg["fallback"]
        if used:
            cur_expr = used
            board_state["expr"] = used
            board_state["scene"] = "face"
            board_state["eyes"] = 0
        cmd("GAZE:CENTER")
        threading.Thread(target=_restore_after_reminder, args=(prev, gen), daemon=True).start()
    except Exception as e:
        print(f"[提醒] 展示失败: {e}")


def _reminder_hold():
    state = desk.status()
    if ota_job["running"]:
        return "固件升级中"
    if state["quiet"]:
        return "安静模式中"
    if state["p"] == 1:
        return "专注中"
    return ""


reminders = ReminderManager(_reminder_trigger, hold=_reminder_hold, spacing=REMINDER_HOLD + 3)


@app.route("/api/reminders/<kind>", methods=["POST"])
def api_reminder_config(kind):
    if kind not in REMINDER_KINDS:
        return jsonify({"ok": False, "error": "未知提醒类型"}), 404
    data = request.get_json(silent=True) or {}
    enabled = data.get("enabled", None)
    interval = data.get("interval", None)
    try:
        st = reminders.configure(kind, enabled=enabled, interval=interval)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "reminder": st})


@app.route("/api/reminders/<kind>/trigger", methods=["POST"])
def api_reminder_trigger(kind):
    if kind not in REMINDER_KINDS:
        return jsonify({"ok": False, "error": "未知提醒类型"}), 404
    if not connected():
        return jsonify({"ok": False, "error": "板子未连接，先连接再试"}), 400
    reason = reminders.trigger_now(kind)
    if reason:
        return jsonify(ok=False, error=reason), 409
    return jsonify(ok=True)


@app.post("/api/reminders/<kind>/done")
def api_reminder_done(kind):
    if kind not in REMINDER_KINDS:
        return jsonify(ok=False, error="未知提醒类型"), 404
    try:
        return jsonify(ok=True, reminder=reminders.acknowledge(kind))
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 409


@app.route("/api/reminders/<kind>/snooze", methods=["POST"])
def api_reminder_snooze(kind):
    if kind not in REMINDER_KINDS:
        return jsonify({"ok": False, "error": "未知提醒类型"}), 404
    data = request.get_json(silent=True) or {}
    try:
        st = reminders.snooze(kind, data.get("minutes"))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "reminder": st})


def _reconnect_watch():
    """蓝牙掉线守护：每 3 秒检查一次，掉了就自动重连。
    只在 ble 模式、开关打开、且当前没人手动切换时动作。
    故意等约 12 秒再重连：给手机 App 留出窗口（板子按 BOOT 键让出连接后，
    手机要在电脑抢回去之前连上）。"""
    global stat, expr_names
    miss = 0   # 连续掉线计数：连续 4 次（约 12 秒）才真重连，防瞬时抖动，也给手机让路
    while True:
        time.sleep(3)
        if ota_job["running"] or not auto_reconnect or user_paused or mode != 'ble' or _reconnecting:
            miss = 0
            continue
        if connected():
            miss = 0
            continue
        miss += 1
        if miss < 4:
            continue
        miss = 0
        # 拿锁，避免和手动按钮/自动重连自己重入
        if not _reconnect_lock.acquire(blocking=False):
            continue
        try:
            print("[自动重连] 蓝牙掉线，正在重连…")
            stat["last_error"] = "蓝牙掉线，正在自动重连…"
            connect_ble()
            if connected():
                r = cmd("LIST")
                if r.startswith("LIST:"):
                    fresh = [x for x in r[5:].split(",") if x]
                    if fresh:
                        expr_names = fresh
                stat["last_error"] = ""
                refresh_board_state()
                print("[自动重连] 成功")
            else:
                stat["last_error"] = "自动重连失败，将重试"
        except Exception as e:
            stat["last_error"] = f"自动重连中：{e}"
        finally:
            _reconnect_lock.release()


def _gate_watch():
    """摇杆松手 5 秒后，把眼睛还给鼠标跟随，免得摇杆一碰就把跟随废掉"""
    while True:
        time.sleep(0.5)
        try:
            if gate.owner == "manual" and manual_gaze_t and time.time() - manual_gaze_t > 5:
                gate.release("manual")
                if mouse.running:
                    gate.take("mouse")
                elif tracker and tracker.running:
                    gate.take("face")
        except Exception:
            pass


DEFAULT_EXPRS = ["happy", "sad", "angry", "surprised", "love", "sleep", "neutral", "blink", "stretch", "drink"]


def _refresh_expr_list():
    """连上后拉一次表情列表；失败保留默认值"""
    global expr_names, cur_expr
    if not connected():
        return
    try:
        r = cmd("LIST")
        if r.startswith("LIST:"):
            fresh = [x for x in r[5:].split(",") if x]
            if fresh:
                expr_names = fresh
                if cur_expr not in expr_names:
                    cur_expr = expr_names[0]
        print(f"[表情] {expr_names}")
    except Exception as e:
        print(f"[表情列表] 读取失败，用默认值: {e}")


def _initial_connect(args):
    """后台线程：首次连接板子。失败也不影响网页打开，后续由自动重连/网页按钮接管。"""
    global _reconnecting, cur_expr
    _reconnecting = True
    _reconnect_lock.acquire()
    try:
        if mode == 'fake':
            print("[假板子] 不接硬件，命令只记录不发送")
        elif mode == 'ble':
            print(f"[蓝牙] 目标设备名 {BLE_NAME}（电脑蓝牙要开着，正在扫描…）")
            try:
                connect_ble()
                print("[蓝牙] 已连接")
            except Exception as e:
                stat["last_error"] = f"蓝牙连接失败：{e}"
                print(f"[蓝牙] 连接失败: {type(e).__name__}: {e}")
        elif mode == 'wifi':
            print(f"[WiFi] 板子 http://{peer_ip}（电脑需连 DeskPet 热点，会断网）")
        else:
            p = args.port or find_port()
            if p:
                try:
                    connect_serial(p)
                except Exception as exc:
                    stat["last_error"] = str(exc)
            else:
                stat["last_error"] = "没找到 CH343 串口（检查 USB 线是否插在 CH343 那个口）"
                print("[串口] 没找到 CH343 下载口")
        _refresh_expr_list()
        refresh_board_state()
    finally:
        _reconnecting = False
        _reconnect_lock.release()


def _open_browser_when_ready(host, port):
    """等 HTTP 服务真正监听上端口后再打开浏览器，避免'打不开网页'"""
    import socket
    url_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    url = f"http://{url_host}:{port}"
    for _ in range(150):
        s = socket.socket()
        s.settimeout(0.2)
        try:
            if s.connect_ex((url_host, port)) == 0:
                break
        finally:
            s.close()
        time.sleep(0.1)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def init():
    global mode, expr_names, cur_expr, peer_ip, ble_device
    ap = argparse.ArgumentParser()
    ap.add_argument("--ble", action="store_true", help="用蓝牙连接（主推，不断网）")
    ap.add_argument("--wifi", action="store_true", help="用 WiFi 连接（会断网）")
    ap.add_argument("--fake", action="store_true", help="不接硬件，假装板子在线（演示/调试）")
    ap.add_argument("--port", default=None, help="串口号")
    ap.add_argument("--peer", default=PEER_IP_DEFAULT)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--http-port", type=int, default=8000)
    ap.add_argument("--open", action="store_true", help="服务就绪后自动打开浏览器")
    args = ap.parse_args()

    peer_ip = args.peer
    if args.fake:
        mode = 'fake'
    elif args.ble:
        mode = 'ble'
    elif args.wifi:
        mode = 'wifi'
    else:
        mode = 'serial'

    # 先用默认表情把网页撑起来，避免连接前页面是空的
    expr_names = list(DEFAULT_EXPRS) + ["fish"]
    cur_expr = "happy"

    print(f"[网页] http://{args.host}:{args.http_port}  （网页先启动，板子连接在后台自动进行）")
    threading.Thread(target=_gate_watch, daemon=True).start()
    threading.Thread(target=desk.watch, daemon=True).start()
    threading.Thread(target=_reconnect_watch, daemon=True).start()
    if mode == 'fake':
        print("[假板子] 不接硬件，命令只记录不发送")
    else:
        threading.Thread(target=_initial_connect, args=(args,), daemon=True).start()
    if args.open:
        threading.Thread(target=_open_browser_when_ready, args=(args.host, args.http_port), daemon=True).start()
    print("[自动重连] 已开启：蓝牙掉线会自动重连，可在网页关闭")
    app.run(host=args.host, port=args.http_port, threaded=True, use_reloader=False)


if __name__ == "__main__":
    init()
