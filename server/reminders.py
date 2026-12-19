# -*- coding: utf-8 -*-
"""久坐 / 喝水提醒调度器。

只在后端调度：到点后回调 on_trigger(kind)，由 server.py 负责让球上出提醒表情、让网页弹提醒。
设置（开关/间隔）持久化到 reminders_state.json，重启服务不丢；下次时间重新计时。
"""
import json
import os
import threading
import time

KINDS = {
    "sit": {
        "name": "久坐提醒", "desc": "站起来活动一下", "default": 45,
        "min": 15, "max": 180, "presets": [30, 45, 60, 90], "snooze": 10,
    },
    "water": {
        "name": "喝水提醒", "desc": "喝口水润润嗓子", "default": 60,
        "min": 15, "max": 240, "presets": [30, 45, 60, 120], "snooze": 10,
    },
}

STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reminders_state.json")


class ReminderManager:
    def __init__(self, on_trigger, tick=1.0, *, hold=lambda: "", spacing=18):
        self.hold, self.spacing = hold, spacing
        self._free_at = 0
        self.on_trigger = on_trigger
        self._lock = threading.RLock()
        self._state = {}
        now = time.time()
        saved = self._load()
        for kind, cfg in KINDS.items():
            s = saved.get(kind, {}) if isinstance(saved, dict) else {}
            enabled = bool(s.get("enabled", False))
            try:
                iv = int(s.get("interval", cfg["default"]))
            except Exception:
                iv = cfg["default"]
            iv = max(cfg["min"], min(cfg["max"], iv))
            self._state[kind] = {
                "enabled": enabled,
                "interval": iv,
                "next_at": (now + iv * 60) if enabled else None,
                "last_trigger": 0.0,
                "last_trigger_at": "",
                "count": 0,
                "completed": 0,
            }
        self._tick = tick
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    # ---------- 持久化 ----------
    def _load(self):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save(self):
        try:
            data = {k: {"enabled": v["enabled"], "interval": v["interval"]}
                    for k, v in self._state.items()}
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, STATE_PATH)
        except Exception as e:
            print(f"[提醒] 保存设置失败: {e}")

    # ---------- 配置 ----------
    def configure(self, kind, enabled=None, interval=None):
        if kind not in KINDS:
            raise KeyError(kind)
        cfg = KINDS[kind]
        with self._lock:
            st = self._state[kind]
            if interval is not None:
                iv = int(interval)
                iv = max(cfg["min"], min(cfg["max"], iv))
                if iv != st["interval"]:
                    st["interval"] = iv
                    if st["enabled"]:
                        st["next_at"] = time.time() + iv * 60
            if enabled is not None:
                on = bool(enabled)
                if on and not st["enabled"]:
                    st["next_at"] = time.time() + st["interval"] * 60
                elif not on:
                    st["next_at"] = None
                st["enabled"] = on
            self._save()
            return self._public(kind)

    def snooze(self, kind, minutes=None):
        if kind not in KINDS:
            raise KeyError(kind)
        cfg = KINDS[kind]
        mins = int(minutes if minutes is not None else cfg["snooze"])
        mins = max(1, min(120, mins))
        with self._lock:
            st = self._state[kind]
            if st["enabled"]:
                st["next_at"] = max(time.time(), st["next_at"] or 0) + mins * 60
            return self._public(kind)

    def acknowledge(self, kind):
        """用户主动完成，单独计数，从完成时间起重算下一次。"""
        with self._lock:
            st = self._state[kind]
            if not st["enabled"]:
                raise ValueError("请先开启提醒")
            st["completed"] += 1
            st["next_at"] = time.time() + st["interval"] * 60
            return self._public(kind)

    def _blocked(self, now):
        return self.hold() or ("上一条提醒展示中" if now < self._free_at else "")

    def _reserve(self, kind, now, automatic):
        st = self._state[kind]
        st["last_trigger"] = now
        st["last_trigger_at"] = time.strftime("%H:%M:%S")
        st["count"] += 1
        if automatic:
            st["next_at"] = now + st["interval"] * 60
        self._free_at = now + self.spacing

    def trigger_now(self, kind):
        """手动测试保留原定时间，显示中不允许覆盖。"""
        if kind not in KINDS:
            raise KeyError(kind)
        with self._lock:
            now = time.time()
            reason = self._blocked(now)
            if reason:
                return reason
            self._reserve(kind, now, False)
        self._fire(kind)
        return ""

    def _fire(self, kind):
        try:
            self.on_trigger(kind)
        except Exception as e:
            print(f"[提醒] 触发 {kind} 失败: {e}")
        finally:
            # 从设备收到命令后算起，给恢复原表情留出余量。
            with self._lock:
                self._free_at = time.time() + self.spacing

    def _step(self):
        with self._lock:
            now = time.time()
            due = [(st["next_at"], kind) for kind, st in self._state.items()
                   if st["enabled"] and st["next_at"] is not None and st["next_at"] <= now]
            if not due or self._blocked(now):
                return
            _, kind = min(due)
            self._reserve(kind, now, True)
        self._fire(kind)

    def _loop(self):
        while True:
            time.sleep(self._tick)
            self._step()

    # ---------- 给网页 / 手机用 ----------
    def _public(self, kind):
        st = self._state[kind]
        cfg = KINDS[kind]
        now = time.time()
        next_in = None
        if st["enabled"] and st["next_at"]:
            next_in = max(0, int(round(st["next_at"] - now)))
        return {
            "kind": kind,
            "name": cfg["name"],
            "desc": cfg["desc"],
            "enabled": st["enabled"],
            "interval": st["interval"],
            "min": cfg["min"],
            "max": cfg["max"],
            "presets": cfg["presets"],
            "snooze_min": cfg["snooze"],
            "next_in": next_in,
            "last_trigger": st["last_trigger"],
            "last_trigger_at": st["last_trigger_at"],
            "count": st["count"],
            "completed": st["completed"],
            "hold": self._blocked(now),
        }

    def status(self):
        with self._lock:
            return {k: self._public(k) for k in KINDS}
