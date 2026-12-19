"""Use only local fixtures. Never read the user's saved API profile or send recordings."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from flask import Flask
import voice


class VoiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.dpapi"
        self.sent = []
        self.config = dict(base="https://example.invalid/v1/chat/completions",
                           model="test", key="fixture-value", stt="ear", tts="speaker", voice="a")
        self.client = self.make_client()

    def make_client(self):
        app = Flask(__name__)
        voice.register(app, lambda cmd: self.sent.append(cmd) or "OK:ACT", lambda: True, self.path)
        return app.test_client()

    def post(self, path, **data):
        return self.client.post("/api/voice/" + path, json=data)

    def apply(self, **data):
        response = self.post("settings", **{**self.config, **data})
        self.assertNotIn(b"fixture-value", response.data)
        return response

    def test_blank_and_local(self):
        url = "/api/voice/settings"
        self.assertFalse(self.client.get(url).json["ready"])
        self.assertEqual(self.post("chat").status_code, 409)
        for kwargs in (dict(headers={"Origin": "https://example.org"}),
                       dict(environ_overrides={"REMOTE_ADDR": "10.0.1.2"}),
                       dict(base_url="http://example.org")):
            self.assertEqual(self.client.get(url, **kwargs).status_code, 403)
        for bad in ("http://example.org", "https://user@host", "https://127.0.0.1", "https://x/?key=x"):
            self.assertEqual(self.apply(base=bad).status_code, 400)
        self.assertEqual(self.apply().json["base"], "https://example.invalid/v1")
        self.assertFalse(self.path.exists())
        self.assertNotIn("key", self.client.get(url).json)
        self.assertEqual(self.apply(key="", base="https://other.invalid").status_code, 400)
        self.assertTrue(self.apply(key="").json["ready"])
        self.assertFalse(self.make_client().get(url).json["ready"])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_remember(self):
        self.apply(remember=True)
        self.assertNotIn(b"fixture-value", self.path.read_bytes())
        self.assertTrue(self.make_client().get("/api/voice/settings").json["ready"])
        self.client.delete("/api/voice/settings")
        self.assertFalse(self.path.exists())

    @patch("voice.upstream")
    def test_stream(self, transport):
        self.apply()
        items = [dict(role="user", content="你好")]
        self.assertEqual(self.post("chat", messages=[dict(role="system", content="bad")]).status_code, 400)
        transport.assert_not_called()
        data = "".join("data: "+json.dumps(dict(choices=[dict(delta=dict(content=c))]))+"\n\n"
                       for c in ("[lo", "ve]", "早", "上好！"))
        response = io.BytesIO((data+"data: [DONE]\n").encode())
        response.headers = {"Content-Type": "text/event-stream"}
        transport.return_value = response
        packets = list(map(json.loads, self.post("chat", messages=items).data.splitlines()))
        self.assertEqual(packets, [dict(mood="love"), dict(text="早"), dict(text="上好！"), dict(done=True)])
        self.assertEqual(transport.call_args.args[1], "/chat/completions")
        self.assertFalse(self.sent)
        transport.side_effect = RuntimeError("fixture-value")
        self.assertNotIn(b"fixture-value", self.post("chat", messages=items).data)

    @patch("voice.upstream")
    def test_audio(self, transport):
        self.apply()
        transport.return_value = io.BytesIO(b'{"text":"words"}')
        r = self.client.post("/api/voice/transcribe", data=b"fixture", content_type="audio/webm")
        self.assertEqual(r.json["text"], "words")
        self.assertIn(b'name="file"', transport.call_args.args[2])
        transport.return_value = io.BytesIO(b"sample")
        self.assertEqual(self.post("speak", text="hi").data, b"sample")
        self.assertEqual(transport.call_args.args[1], "/audio/speech")


    @patch("voice.upstream")
    def test_suggestions_are_ui_only(self, transport):
        self.apply()
        data = "".join("data: "+json.dumps(dict(choices=[dict(delta=dict(content=c))]))+"\n\n"
                       for c in ("[happ", "y|foc", "us:25:", "5]", "请点按钮确认。"))
        response = io.BytesIO((data+"data: [DONE]\n").encode())
        response.headers = {"Content-Type": "text/event-stream"}
        transport.return_value = response
        items = [dict(role="user", content="想专注25分钟")]
        packets = list(map(json.loads, self.post("chat", messages=items).data.splitlines()))
        self.assertEqual(packets, [dict(mood="happy"), dict(suggestion=dict(
            kind="focus", work=25, rest=5)), dict(text="请点按钮确认。"), dict(done=True)])
        self.assertEqual(self.sent, [])

    def test_reject_unsafe_suggestions(self):
        self.assertEqual(voice.suggestion("bright:100"), dict(kind="bright", level=100))
        self.assertEqual(voice.suggestion("clock"), dict(kind="clock"))
        for op in ("OTAEND", "DESK:STOP", "quiet:x", "clock|foo", "camera", "pause:1",
                   "focus:100:1", "focus:1:61", "focus:-2:10", "focus:0:0", "bright:0",
                   "bright:4", "bright:110", "bright:²", "bright:50\n", "bright:"+"9"*10000):
            self.assertIsNone(voice.suggestion(op))

    def test_action_scope(self):
        self.post("act", stage="listen", session="a")
        self.post("act", stage="think", session="b")
        self.post("act", stage="off", session="a")
        self.post("act", stage="speak", session="b", mood="love")
        self.post("act", stage="level", session="b", level=70)
        self.post("act", stage="off", session="b")
        self.assertEqual(self.post("act", session="x", stage="speak", mood="OTAEND").status_code, 400)
        self.assertEqual(self.sent, ["ACT:L", "ACT:T", "ACT:S:love", "ACT:V:70", "ACT:OFF"])
