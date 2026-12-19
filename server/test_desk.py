import unittest
from unittest.mock import Mock, patch

from flask import Flask
import desk


class TestDesk(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.send = Mock()
        self.link = "fake"
        self.busy = False
        self.clock = desk.Desk(self.send, lambda: self.link, lambda: self.busy)
        self.clock.register(self.app)
        self.client = self.app.test_client()

    def call(self, op, **kw):
        return self.client.post("/api/desk", json=dict(action=op, **kw))

    def test_timer(self):
        with patch("desk.time.monotonic") as now:
            now.return_value = 1000
            r = self.call("start", seconds=1500, rest=300)
            self.assertEqual(r.json["desk"]["left"], 1500)
            self.assertEqual(self.call("start", seconds=1500, rest=300).status_code, 409)
            now.return_value += 12
            self.call("pause")
            now.return_value += 30
            self.assertEqual(self.clock.status()["left"], 1488)
            self.call("resume")
            now.return_value += 1490
            self.assertEqual(self.clock.status()["left"], 298)
            self.assertEqual(self.clock.status()["p"], 2)
            self.assertEqual(self.clock.status()["done"], 1)
            self.assertEqual(self.call("skip").json["desk"]["p"], 0)
            self.assertEqual(self.clock.status()["sec"], 1500)
            self.call("start", seconds=15, rest=5)
            self.call("skip")
            self.assertEqual(self.clock.status()["done"], 1)
            self.assertEqual(self.call("stop").json["desk"]["p"], 0)
        self.send.assert_not_called()

    def test_quiet(self):
        self.clock.exchange("DESK:TIME:82795")
        self.call("night", enabled=True, start=1380, end=420)
        self.assertFalse(self.clock.quiet())
        s = self.clock.status()
        self.assertEqual(desk.projected(s, 6)["quiet"], 1)
        self.assertTrue(desk.night({**s, "tod": 123}))
        self.assertFalse(desk.night({**s, "tod": 25200}))
        self.call("quiet", enabled=True)
        self.assertTrue(self.clock.quiet())
        self.call("quiet", enabled=False)
        self.assertFalse(self.clock.quiet())

    def test_cache_and_reconnect(self):
        self.link = ("ble", 42)
        self.send.side_effect = self.clock.virtual.send
        self.call("clock", enabled=True)
        self.assertEqual(self.send.call_count, 2)
        for _ in range(100):
            self.assertTrue(self.clock.status()["clock"])
        self.assertEqual(self.send.call_count, 2)
        self.link = None
        self.assertFalse(self.clock.status()["available"])
        self.assertEqual(self.call("pause").status_code, 409)
        self.link = ("ble", 101)
        self.assertFalse(self.clock.status()["available"])
        self.call("sync")
        self.assertTrue(self.clock.status()["clock"])
        self.busy = True
        self.assertEqual(self.call("stop").status_code, 409)
        self.assertEqual(self.send.call_count, 3)

    def test_invalid(self):
        self.assertEqual(self.call("start", seconds=True, rest=5).status_code, 400)
        self.assertEqual(self.call("start", seconds=6000, rest=0).status_code, 400)
        self.assertEqual(self.call("clock", enabled="false").status_code, 400)
        self.assertEqual(self.call("night", enabled=True, start=1, end=1).status_code, 400)
        self.assertEqual(self.call("OTAEND").status_code, 400)
        self.assertEqual(self.call("pause").status_code, 409)
        self.assertIsNone(desk.decode("OK:DESK:p=1,left=4"))
        self.assertIsNone(desk.decode("ERR:BUSY"))
        self.assertIsNone(desk.decode("OK:DESK:p=no"))
