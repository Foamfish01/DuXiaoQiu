"""Read-through cache for the device-owned desk clock. No per-browser BLE polling."""
import threading
import time

from flask import jsonify, request

EMPTY = dict(p=0, left=0, full=0, pause=0, rest=0, tod=-1, clock=0, quiet=0,
             a=-1, b=-1, done=0, sec=0, imu=0, move=1, mg=0, hits=0, shake=0)


def now_seconds():
    local = time.localtime()
    return local.tm_hour*3600 + local.tm_min*60 + local.tm_sec


def decode(resp):
    if not isinstance(resp, str) or not resp.startswith("OK:DESK:"):
        return None
    try:
        fields = dict(p.split("=", 1) for p in resp[8:].split(","))
        values = {k: int(fields[k]) for k in EMPTY}
    except (KeyError, ValueError):
        return None
    if values["p"] not in (0, 1, 2) or not 0 <= values["left"] <= values["full"] <= 5940:
        return None
    return values


def command(body):
    if not isinstance(body, dict):
        raise ValueError
    op = body.get("action")
    if op in ("pause", "resume", "stop", "skip"):
        return "DESK:" + op.upper()
    if op == "sync":
        return f"DESK:TIME:{now_seconds()}"
    if op == "start":
        work, rest = body.get("seconds"), body.get("rest")
        if type(work) is int and type(rest) is int and 1 <= work <= 5940 and 0 <= rest <= 3600:
            return f"DESK:START:{work}:{rest}"
    if op in ("move", "quiet", "clock") and type(body.get("enabled")) is bool:
        return f"DESK:{op.upper()}:{int(body['enabled'])}"
    if op == "night":
        if body.get("enabled") is False:
            return "DESK:NIGHT:OFF"
        a, b = body.get("start"), body.get("end")
        if (body.get("enabled") is True and type(a) is int and type(b) is int and
                0 <= a < 1440 and 0 <= b < 1440 and a != b):
            return f"DESK:NIGHT:{a}:{b}"
    raise ValueError


def night(s):
    a, b, m = s["a"], s["b"], s["tod"]//60
    if a < 0 or b < 0 or m < 0:
        return False
    return a <= m < b if a < b else m >= a or m < b


def projected(original, elapsed):
    s = original.copy()
    if s["tod"] >= 0:
        before = night(s)
        if s["tod"]+elapsed >= 86400:
            s.update(done=0, sec=0)
        s["tod"] = int(s["tod"]+elapsed) % 86400
        if before != night(s):
            s["quiet"] = int(night(s))
    if s["p"] and not s["pause"]:
        s["left"] -= int(elapsed)
        if s["left"] <= 0 and s["p"] == 1:
            if not (original["tod"] + original["left"] < 86400 <= original["tod"] + elapsed):
                s["done"] += 1
                s["sec"] += s["full"]
            s.update(p=2, full=s["rest"], left=s["left"]+s["rest"])
        if s["left"] <= 0:
            s.update(p=0, left=0, full=0, rest=0, pause=0)
    if elapsed >= 1.8:
        s["shake"] = 0
    return s


class VirtualBoard:
    """Imitate only the clock protocol for --fake. No sensors are claimed."""
    def __init__(self):
        self.state = {**EMPTY, "tod": now_seconds()}
        self.stamp = time.monotonic()

    def send(self, cmd):
        parts = cmd.split(":")
        op = parts[1] if len(parts) > 1 else ""
        now = time.monotonic()
        s = projected(self.state, now-self.stamp)
        if op == "START":
            if s["p"]:
                return "ERR:BUSY"
            work, rest = map(int, parts[2:])
            s.update(p=1, full=work, left=work, rest=rest, pause=0)
        elif op == "SKIP" and s["p"] == 1 and s["rest"]:
            s.update(p=2, full=s["rest"], left=s["rest"], pause=0)
        elif op == "STOP" or (op == "SKIP" and s["p"]):
            s.update(p=0, left=0, full=0, rest=0, pause=0)
        elif op in ("RESUME", "PAUSE") and s["p"]:
            s["pause"] = int(op == "PAUSE")
        elif op in ("QUIET", "CLOCK", "MOVE"):
            s[op.lower()] = int(parts[2])
        elif op == "NIGHT":
            before = night(s)
            s["a"], s["b"] = (-1, -1) if parts[2]=="OFF" else map(int, parts[2:])
            if before or s["a"] >= 0:
                s["quiet"] = int(night(s))
        elif op == "TIME":
            s["tod"] = int(parts[2])
        elif op:
            return "ERR:DESK"
        if op:
            self.state, self.stamp = s, now
        return "OK:DESK:" + ",".join(f"{k}={v}" for k,v in s.items())


class Desk:
    def __init__(self, send, link, busy):
        self.send, self.link, self.busy = send, link, busy
        self.lock = threading.Lock()
        self.cache = (EMPTY, time.monotonic(), None)
        self.sync_at = self.last_seen = 0
        self.virtual = VirtualBoard()
        self.link_id = None

    def status(self, viewed=False):
        now = time.monotonic()
        if viewed:
            self.last_seen = now
        original, stamp, mode = self.cache
        current = self.link()
        if not current or current != mode:
            return {**EMPTY, "available": False}
        return {**projected(original, max(0, now-stamp)), "available": True}

    def quiet(self):
        return bool(self.status()["quiet"])

    def exchange(self, cmd):
        with self.lock:
            link = self.link()
            if not link or self.busy():
                raise RuntimeError("请确认桌宠已连接且未在升级")
            if link != self.link_id:
                self.link_id = link
                self.sync_at = 0
            if not self.sync_at and not cmd.startswith("DESK:TIME:"):
                self._exchange(command({"action":"sync"}), link)
            return self._exchange(cmd, link)

    def _exchange(self, cmd, link):
        reply = self.virtual.send(cmd) if link == "fake" else self.send(cmd)
        if reply == "ERR:BUSY":
            raise RuntimeError("已有计时进行中，请先结束这一轮")
        data = decode(reply)
        if data is None or self.link() != link:
            raise RuntimeError("未读到计时状态，请检查连接和固件版本")
        self.cache = (data, time.monotonic(), link)
        if cmd.startswith("DESK:TIME:"):
            self.sync_at = time.monotonic()
        return {**data, "available": True}

    def watch(self):
        previous = None
        while True:
            link = self.link()
            wait = 1
            if link and not self.busy():
                now = time.monotonic()
                sync = previous != link or now-self.sync_at >= 900
                try:
                    s = self.exchange(command({"action":"sync"}) if sync else "DESK")
                    previous = link
                    wait = 2.0 if now-self.last_seen < 10 else 15.0
                    if s["p"] and not s["pause"]:
                        wait = min(wait, max(.7, s["left"]+.08))
                except Exception:
                    wait = 8
            elif not link:
                previous = None
                self.link_id = None
            time.sleep(wait)

    def register(self, app):
        @app.post("/api/desk")
        def update_desk():
            try:
                cmd = command(request.get_json(silent=True))
                state = self.exchange(cmd)
                return jsonify(ok=True, desk=state)
            except ValueError:
                return jsonify(ok=False, error="请检查时长和起止时间"), 400
            except RuntimeError as exc:
                return jsonify(ok=False, error=str(exc)), 409
