# -*- coding: utf-8 -*-
"""
任务状态灯：把 WorkBuddy（或任何脚本）的执行状态，翻译成球上的表情 + 眼神。

只用固件现有的三条命令：EXPR / GAZE / BRIGHT，不烧固件。

五种状态：
    idle     待机     中性脸，眼神回正
    working  干活中   中性脸，眼睛缓慢左右扫视（像在思考）
    done     做完了   笑脸，5 秒后自动回待机
    error    出错了   生气脸，眼神轻微发抖（不自动消失）
    waiting  等你确认 中性脸，盯着你轻轻点头

用法（在 server.py 里）：
    a = AgentState(send_fn, allow_fn=lambda: gate.allow('agent'))
    a.set_state('working', label='改嘴型')
    a.status()
"""
import math
import threading
import time

STATES = {
    "idle":    {"name": "待机",     "expr": "neutral"},
    "working": {"name": "干活中",   "expr": "neutral"},
    "done":    {"name": "做完了",   "expr": "happy"},
    "error":   {"name": "出错了",   "expr": "angry"},
    "waiting": {"name": "等你确认", "expr": "neutral"},
}

DONE_HOLD = 5.0      # 做完后停留几秒再回待机


class AgentState:
    def __init__(self, send_fn, allow_fn=None, interval=0.08):
        self.send_fn = send_fn
        self.allow_fn = allow_fn or (lambda: True)
        self.interval = interval

        self.state = "idle"
        self.label = ""
        self.on_expr = None             # 回调：把「球上现在是哪个表情」告诉外层
        self.gx = 0.0
        self.gy = 0.0
        self.base_bright = 100          # 用户设定的亮度，闪完要还回去
        self._t_state = time.time()
        self._t0 = time.time()
        self._sent = (None, None)
        self._last_bright = None
        self._expr_sent = None
        self._force_expr = False        # 启动时保留板上已有画面，直至收到任务事件
        self._bright_restored = True
        self._running = True
        self._lock = threading.Lock()
        self.error = ""

        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    # ---------- 外部调用 ----------
    def set_state(self, state, label="", touch_expr=True):
        """touch_expr=False：只退出状态灯，别动屏幕上现有的表情（手动换脸时用）"""
        state = (state or "").strip().lower()
        if state not in STATES:
            return False, f"未知状态 {state}，可选：{','.join(STATES)}"
        with self._lock:
            if state != self.state:
                self._t_state = time.time()
                self._bright_restored = True
            if touch_expr:
                self._expr_sent = None      # 强制重发一次表情
            self._force_expr = touch_expr
            self.state = state
            self.label = label or ""
            self._t_state = time.time()
        return True, STATES[state]["name"]

    def set_base_bright(self, v):
        try:
            self.base_bright = max(0, min(100, int(v)))
            self._bright_restored = True
            self._last_bright = None
        except Exception:
            pass

    # ---------- 主循环 ----------
    def _loop(self):
        time.sleep(0.4)      # 等 server.py 把 cmd() 定义完再发第一条
        while self._running:
            try:
                self._tick()
            except Exception as e:
                self.error = str(e)
            time.sleep(self.interval)

    def _tick(self):
        with self._lock:
            state = self.state
            elapsed = time.time() - self._t_state
        t = time.time() - self._t0

        # 做完停留一段时间后自动回待机
        if state == "done" and elapsed > DONE_HOLD:
            self.set_state("idle")
            return

        # 表情：状态变了才发（手动换脸后的 idle 不动表情）
        want_expr = STATES[state]["expr"]
        if self._force_expr and want_expr != self._expr_sent:
            if self._send("EXPR:" + want_expr) and self.on_expr:
                try:
                    self.on_expr(want_expr)
                except Exception:
                    pass
            self._expr_sent = want_expr

        # 眼神：每个状态一套小动作
        if state == "working":
            tx = 42.0 * math.sin(t * 0.85)
            ty = 7.0 * math.sin(t * 0.42)
        elif state == "waiting":
            tx = 0.0
            ty = 6.0 * math.sin(t * 1.6)          # 轻轻点头，像在等你回话
        elif state == "error":
            tx = 7.0 * math.sin(t * 6.1)          # 轻微发抖
            ty = 4.0 * math.sin(t * 4.3)
        elif state == "done":
            tx, ty = 0.0, -4.0
        else:                                      # idle
            tx, ty = 0.0, 0.0

        self.gx += (tx - self.gx) * 0.20
        self.gy += (ty - self.gy) * 0.20

        sx, sy = self._sent
        # 视线变化超过 3 才发一条，减少蓝牙命令数量（板子侧本身还有平滑，不会顿）
        moved = (sx is None or abs(self.gx - sx) >= 3.0 or abs(self.gy - sy) >= 3.0)
        if moved:
            if self._send(f"GAZE:{int(self.gx)}:{int(self.gy)}"):
                self._sent = (self.gx, self.gy)

        # 不再靠闪亮度提示“做完了”（自动同步后每轮回答都闪会很烦），只保持笑脸；亮度始终归还用户设定
        if not self._bright_restored:
            self._send_bright(self.base_bright)
            self._bright_restored = True

    # ---------- 发命令（失败不抛） ----------
    def clear_error(self):
        self.error = ""

    def _send(self, text):
        if text.startswith("GAZE") and not self.allow_fn():
            return False
        try:
            self.send_fn(text)
            self.error = ""
            return True
        except Exception as e:
            self.error = str(e)
            return False

    def _send_bright(self, v):
        try:
            self.send_fn(f"BRIGHT:{v}")
            self._last_bright = v
            self.error = ""
        except Exception as e:
            self.error = str(e)

    # ---------- 给网页用 ----------
    def status(self):
        info = STATES.get(self.state, {})
        return {
            "state": self.state,
            "name": info.get("name", self.state),
            "label": self.label,
            "expr": self._expr_sent or info.get("expr"),
            "since": round(time.time() - self._t_state, 1),
            "gx": int(self.gx),
            "gy": int(self.gy),
            "error": self.error,
        }
