"""电脑端对话。只在用户配置后发起请求，不记录密钥、录音和对话。"""
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import secrets
import threading
from urllib import error, parse, request as http

from flask import Blueprint, Response, jsonify, request

MOODS = ("happy", "sad", "angry", "surprised", "love", "sleep", "neutral",
         "blink", "stretch", "drink")
DEFAULT = dict(base="", model="", key="", wake="笃小球", prompt="", stt="", tts="",
               voice="", remember=False)
PROMPT = ("你是圆屏桌宠笃小球。用用户的语言自然简短地回答，适合直接朗读。"
          "根据提问和回答的情绪，在开头放一个英文表情标记，如 [happy]。可用 "
          + "、".join(MOODS) + "。正文用纯文本，不使用表情标记，不声称执行了现实操作。"
          "仅在用户明确想控制桌宠时，可以在开头的表情标记内用竖线附加一个操作建议，"
          "例如 [happy|focus:25:5] 表示专注25分钟休息5分钟。专注范围1到99，休息0到60。"
          "另可用 bright:70（亮度5至100）、clock（时钟）、face（关闭时钟）、quiet（安静熄屏）、"
          "pause（暂停计时）、resume（继续计时）。正文提醒用户点按钮确认。其他情况只写表情。")
STORE = Path.home() / ".deskpet" / "voice.dpapi"
MAX_BYTES = 6 * 1024 * 1024


class Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protect(data, encrypt):
    if os.name != "nt":
        raise OSError("Windows required")
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    dll = ctypes.windll.crypt32
    fn = dll.CryptProtectData if encrypt else dll.CryptUnprotectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise OSError("DPAPI")
    try:
        return ctypes.string_at(dest.data, dest.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def validate(data, old):
    if not isinstance(data, dict):
        raise ValueError("配置格式有误")
    cfg = DEFAULT.copy()
    for k in cfg:
        if k == "remember":
            cfg[k] = data.get(k) is True
            continue
        value = data.get(k, cfg[k])
        if not isinstance(value, str) or len(value) > (2048 if k in ("key", "prompt") else 256):
            raise ValueError("配置项过长或格式不正确")
        cfg[k] = value.strip()
    base = cfg["base"].rstrip("/")
    cfg["base"] = base.removesuffix("/chat/completions")
    u = parse.urlsplit(cfg["base"])
    if (u.scheme != "https" or not u.hostname or u.username is not None or
            u.query or u.fragment or "\\" in base or not base.isascii() or
            any(ord(c) <= 32 for c in base)):
        raise ValueError("请填写服务商提供的 HTTPS 接口根地址，可包含 /v1")
    try:
        addr = ipaddress.ip_address(u.hostname)
    except ValueError:
        addr = None
    if (addr and not addr.is_global) or u.hostname.rstrip(".") == "localhost" or u.port == 0:
        raise ValueError("请使用云端服务的 HTTPS 地址")
    if not cfg["key"] and cfg["base"] == old["base"]:
        cfg["key"] = old["key"]
    if not cfg["key"] or not cfg["model"]:
        raise ValueError("请填写模型名和密钥。更换地址后需要重新填写密钥")
    if not all(32 < ord(c) < 127 for c in cfg["key"]):
        raise ValueError("密钥格式不正确")
    if cfg["tts"] and not cfg["voice"]:
        raise ValueError("使用语音合成接口时还需填写音色名")
    cfg["wake"] = cfg["wake"] or DEFAULT["wake"]
    return cfg


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def upstream(cfg, path, body, mime="application/json"):
    if not isinstance(body, bytes):
        body = json.dumps(body, ensure_ascii=False).encode()
    req = http.Request(cfg["base"] + path, data=body, headers={
        "Authorization": "Bearer " + cfg["key"], "Content-Type": mime})
    return http.build_opener(NoRedirect).open(req, timeout=35)


def failure(exc):
    if isinstance(exc, error.HTTPError):
        exc.close()
        return {401: "密钥未通过验证", 403: "请检查密钥权限", 404: "请检查接口地址和模型名",
                429: "服务暂时限流，请检查额度或稍后重试"}.get(exc.code, f"服务返回 {exc.code}，请检查接口配置")
    return "没有收到有效回复，请检查网络和服务商的接口格式"


def limited(response):
    data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError()
    return data


def fragments(response):
    if "application/json" in response.headers.get("Content-Type", ""):
        yield json.loads(limited(response))["choices"][0]["message"]["content"]
        return
    size = 0
    while True:
        line = response.readline(65537)
        if not line:
            return
        size += len(line)
        if len(line) > 65536 or size > MAX_BYTES:
            raise ValueError()
        if line.startswith(b"data:"):
            data = line[5:].strip()
            if data == b"[DONE]":
                return
            obj = json.loads(data)
            if "error" in obj:
                raise ValueError()
            choices = obj.get("choices")
            if choices:
                piece = choices[0].get("delta", {}).get("content")
                if piece:
                    yield piece


def packet(**kw):
    return json.dumps(kw, ensure_ascii=False) + "\n"


def suggestion(value):
    """Return typed UI hints only. No model text is forwarded to a device."""
    fields = value.split(":")
    op = fields[0]
    if op in ("clock", "face", "quiet", "pause", "resume") and len(fields) == 1:
        return {"kind": op}
    if not all(x.isascii() and x.isdigit() and len(x) <= 3 for x in fields[1:]):
        return None
    if op == "focus" and len(fields) == 3:
        work, rest = map(int, fields[1:])
        if 1 <= work <= 99 and 0 <= rest <= 60:
            return {"kind": op, "work": work, "rest": rest}
    if op == "bright" and len(fields) == 2 and 5 <= int(fields[1]) <= 100:
        return {"kind": op, "level": int(fields[1])}
    return None


def answer(cfg, messages):
    pending, total, started = "", 0, False
    try:
        body = dict(model=cfg["model"], stream=True, messages=messages)
        with upstream(cfg, "/chat/completions", body) as response:
            for chunk in fragments(response):
                if not started:
                    pending = (pending + chunk).lstrip()
                    if not pending or (pending.startswith("[") and "]" not in pending and len(pending) < 40):
                        continue
                    tag, end, rest = pending[1:].partition("]")
                    mood, _, value = tag.partition("|")
                    if pending.startswith("[") and end and mood in MOODS:
                        yield packet(mood=mood)
                        hint = suggestion(value)
                        if hint:
                            yield packet(suggestion=hint)
                        pending = rest.lstrip()
                    chunk, started = pending, True
                if chunk:
                    chunk = chunk[:8000-total]
                    total += len(chunk)
                    yield packet(text=chunk)
                    if total >= 8000:
                        break
        if not total:
            raise ValueError()
        yield packet(done=True)
    except Exception as exc:
        yield packet(error=failure(exc))


def register(app, send, connected, storage=STORE):
    api = Blueprint("voice", __name__, url_prefix="/api/voice")
    lock = threading.Lock()
    cfg = DEFAULT.copy()
    owner = ""
    if storage.exists():
        try:
            cfg = validate(json.loads(protect(storage.read_bytes(), False)), DEFAULT)
        except Exception:
            pass

    @api.before_request
    def local():
        if (request.remote_addr not in ("127.0.0.1", "::1") or
                parse.urlsplit(request.host_url).hostname not in ("localhost", "127.0.0.1", "::1") or
                request.headers.get("Origin", request.host_url.rstrip("/")) != request.host_url.rstrip("/") or
                request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")):
            return jsonify(error="请使用本机控制台"), 403
        if request.method == "POST":
            if request.content_length is None or request.content_length > MAX_BYTES:
                return jsonify(error="内容太长，请缩短后重试"), 413
            if request.endpoint != "voice.transcribe" and not request.is_json:
                return jsonify(error="请使用 JSON"), 415
        if request.endpoint not in ("voice.settings", "voice.act") and not cfg["key"]:
            return jsonify(error="请先填写对话 API"), 409

    @api.after_request
    def no_store(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.route("/settings", methods=["GET", "POST", "DELETE"])
    def settings():
        nonlocal cfg
        with lock:
            if request.method != "GET":
                try:
                    new = DEFAULT.copy() if request.method == "DELETE" else validate(request.get_json(), cfg)
                    if new["remember"]:
                        blob = protect(json.dumps(new).encode(), True)
                        storage.parent.mkdir(parents=True, exist_ok=True)
                        tmp = storage.with_suffix(".tmp")
                        tmp.write_bytes(blob)
                        tmp.replace(storage)
                    else:
                        storage.unlink(missing_ok=True)
                    cfg = new
                except ValueError:
                    return jsonify(error="请检查 HTTPS 地址、模型名、密钥和可选音色。更换地址须重填密钥"), 400
                except OSError:
                    return jsonify(error="无法更新加密配置，请检查文件权限或取消记住配置"), 400
            return jsonify({**{k: v for k, v in cfg.items() if k != "key"}, "ready": bool(cfg["key"])})

    @api.post("/chat")
    def chat():
        data = request.get_json()
        items = data.get("messages") if isinstance(data, dict) else None
        if not isinstance(items, list) or not 1 <= len(items) <= 13 or len(items) % 2 != 1:
            return jsonify(error="对话记录格式错误"), 400
        snapshot = cfg
        messages = [dict(role="system", content=PROMPT + "\n" + snapshot["prompt"])]
        for i, item in enumerate(items):
            role = "assistant" if i % 2 else "user"
            if (not isinstance(item, dict) or item.get("role") != role or
                    not isinstance(item.get("content"), str) or not 0 < len(item["content"]) <= 8000):
                return jsonify(error="消息格式或长度错误"), 400
            messages.append(dict(role=role, content=item["content"]))
        return Response(answer(snapshot, messages), mimetype="application/x-ndjson")

    @api.post("/transcribe")
    def transcribe():
        snapshot = cfg
        mime = request.mimetype
        ext = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg"}.get(mime)
        if not ext or not snapshot["stt"] or not request.content_length:
            return jsonify(error="录音格式不受支持或未填转写模型"), 400
        boundary = secrets.token_hex(16)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n'
                f'{snapshot["stt"]}\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="input.{ext}"\r\nContent-Type: {mime}\r\n\r\n').encode()
        body += request.get_data() + f"\r\n--{boundary}--\r\n".encode()
        try:
            with upstream(snapshot, "/audio/transcriptions", body, "multipart/form-data; boundary=" + boundary) as res:
                words = json.loads(limited(res))["text"].strip()
                return jsonify(text=words[:2000])
        except Exception as exc:
            return jsonify(error=failure(exc)), 502

    @api.post("/speak")
    def speak():
        data, snapshot = request.get_json(), cfg
        words = data.get("text") if isinstance(data, dict) else ""
        if not (snapshot["tts"] and isinstance(words, str) and 0 < len(words) <= 1000):
            return jsonify(error="请检查朗读内容和语音模型"), 400
        body = dict(model=snapshot["tts"], voice=snapshot["voice"], input=words, response_format="mp3")
        try:
            with upstream(snapshot, "/audio/speech", body) as res:
                return Response(limited(res), mimetype="audio/mpeg")
        except Exception as exc:
            return jsonify(error=failure(exc)), 502

    @api.post("/act")
    def act():
        nonlocal owner
        data = request.get_json()
        if not isinstance(data, dict):
            return jsonify(error="动作格式错误"), 400
        stage, session = data.get("stage"), data.get("session")
        if not isinstance(session, str) or not 1 <= len(session) <= 64 or not isinstance(stage, str):
            return jsonify(error="动作格式错误"), 400
        command = {"listen": "L", "think": "T", "off": "OFF", "keep": "KEEP"}.get(stage)
        if stage == "speak" and data.get("mood") in MOODS:
            command = "S:" + data["mood"]
        if stage == "level" and type(data.get("level")) is int and 0 <= data["level"] <= 100:
            command = "V:" + str(data["level"])
        if not command:
            return jsonify(error="动作无效"), 400
        with lock:
            if stage in ("listen", "think", "speak"):
                owner = session
            if session != owner or not connected():
                return jsonify(delivered=False)
            if stage == "off":
                owner = ""
            result = send("ACT:" + command)
            return jsonify(delivered=str(result).startswith("OK:ACT"))

    app.register_blueprint(api)
