# -*- coding: utf-8 -*-
"""
鼠标跟随：读系统鼠标位置，转成 GAZE 让球上的眼睛盯着鼠标跑。

不用装任何第三方库：
  Windows  -> ctypes 调 user32.GetCursorPos / GetSystemMetrics
  其它平台 -> tkinter 的 winfo_pointerxy（隐藏窗口）

用法（在 server.py 里）：
    m = MouseFollower(send_fn, allow_fn=lambda: gate.allow('mouse'))
    m.start(); m.set_gain(1.2); m.status(); m.stop()

坐标约定：
    鼠标在屏幕正中 -> GAZE:0:0（眼睛回正）
    鼠标在屏幕左边缘 -> GAZE:-100:0（眼睛看左）
    鼠标在屏幕右边缘 -> GAZE:100:0
"""
import sys
import threading
import time


class MouseFollower:
    def __init__(self, send_fn, allow_fn=None, interval=0.05, gain=1.0, deadzone=0.05):
        self.send_fn = send_fn          # send_fn("GAZE:x:y")
        self.allow_fn = allow_fn or (lambda: True)
        self.interval = interval        # 最小发送间隔（秒）
        self.gain = gain                # 跟随强度
        self.deadzone = deadzone        # 中心死区（占比），避免鼠标微动让眼睛乱抖

        self.thread = None
        self.running = False
        self.gx = 0.0                   # 平滑后视线
        self.gy = 0.0
        self.cursor = None              # (x, y, 屏宽, 屏高)
        self.error = ""
        self._sent = (None, None)
        self._pos_fn = self._make_pos_fn()

    # ---------- 取鼠标位置 ----------
    def _make_pos_fn(self):
        if sys.platform.startswith("win"):
            import ctypes

            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int)]

            user32 = ctypes.windll.user32

            def get_pos():
                p = POINT()
                if not user32.GetCursorPos(ctypes.byref(p)):
                    raise OSError("GetCursorPos 失败")
                return p.x, p.y, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

            return get_pos

        # 非 Windows：用 tkinter 取指针
        def get_pos():
            import tkinter
            root = tkinter.Tk()
            root.withdraw()
            try:
                x, y = root.winfo_pointerxy()
                return x, y, root.winfo_screenwidth(), root.winfo_screenheight()
            finally:
                root.destroy()

        return get_pos

    # ---------- 生命周期 ----------
    def start(self):
        if self.running:
            return True, "已在跟随中"
        try:
            self._pos_fn()      # 先探一次，取不到就别开了
        except Exception as e:
            self.error = f"读不到鼠标位置: {e}"
            return False, self.error
        self.running = True
        self.error = ""
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return True, "鼠标跟随已开启"

    def stop(self, recenter=True):
        self.running = False
        if self.thread:
            self.thread.join(timeout=1.5)
            self.thread = None
        self.gx = self.gy = 0.0
        self._sent = (None, None)
        if recenter:
            try:
                self.send_fn("GAZE:CENTER")
            except Exception:
                pass
        return True, "鼠标跟随已关闭"

    def set_gain(self, v):
        try:
            self.gain = max(0.4, min(2.0, float(v)))
        except Exception:
            pass
        return self.gain

    # ---------- 主循环 ----------
    def _loop(self):
        last_send = 0.0
        while self.running:
            try:
                px, py, sw, sh = self._pos_fn()
                self.cursor = (px, py, sw, sh)
                self.error = ""
            except Exception as e:
                self.error = str(e)
                time.sleep(0.5)
                continue

            if sw <= 0 or sh <= 0:
                time.sleep(0.1)
                continue

            # 归一化到 -1..1，屏幕中心为 0
            nx = (px - sw / 2.0) / (sw / 2.0)
            ny = (py - sh / 2.0) / (sh / 2.0)
            if abs(nx) < self.deadzone:
                nx = 0.0
            if abs(ny) < self.deadzone:
                ny = 0.0

            tx = max(-95.0, min(95.0, nx * 100.0 * self.gain))
            ty = max(-95.0, min(95.0, ny * 100.0 * self.gain))

            # 本地平滑（板子还有一层插值，双保险）
            self.gx += (tx - self.gx) * 0.35
            self.gy += (ty - self.gy) * 0.35

            now = time.time()
            sx, sy = self._sent
            moved = (sx is None or abs(self.gx - sx) >= 1.5 or abs(self.gy - sy) >= 1.5)
            if moved and now - last_send >= self.interval:
                if self.allow_fn():
                    try:
                        self.send_fn(f"GAZE:{int(self.gx)}:{int(self.gy)}")
                        self._sent = (self.gx, self.gy)
                        self.error = ""
                    except Exception as e:
                        self.error = str(e)
                else:
                    self._sent = (None, None)
                last_send = now
            elif not self.allow_fn():
                self._sent = (None, None)

            time.sleep(0.012 if moved else 0.025)

    # ---------- 给网页用 ----------
    def status(self):
        c = self.cursor or (0, 0, 0, 0)
        return {
            "running": self.running,
            "gx": int(self.gx),
            "gy": int(self.gy),
            "gain": round(self.gain, 2),
            "cursor": {"x": c[0], "y": c[1], "w": c[2], "h": c[3]},
            "error": self.error,
        }
