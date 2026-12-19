"""无设备回归测试。在 server 目录执行 python -m unittest test_studio。"""
import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import server as s


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.app = s.app.test_client()
        self.saved = s.mode, s.user_paused, s.expr_names, s.cur_expr, dict(s.board_state)
        s.mode = "fake"
        s.user_paused = False
        s.expr_names = s.DEFAULT_EXPRS + ["fish"]
        s.cur_expr = "happy"

    def tearDown(self):
        s.mode, s.user_paused, s.expr_names, s.cur_expr, board = self.saved
        s.board_state.clear()
        s.board_state.update(board)

    def post(self, path):
        return self.app.post("/api/" + path, json={}).get_json()

    def test_controls(self):
        for name in s.DEFAULT_EXPRS:
            self.assertTrue(self.post("expr/" + name)["ok"])
        self.assertTrue(self.post("scene/fish")["ok"])
        self.assertTrue(self.post("gaze/-45/21")["ok"])
        self.assertEqual(s.board_state["scene"], "face")
        self.assertEqual(s.cur_expr, "drink")
        self.assertTrue(self.post("eyes/1")["ok"])
        self.assertEqual(s.board_state["eyes"], 1)
        self.post("expr/happy")
        self.assertEqual(s.board_state["eyes"], 0)
        self.post("gaze/circle")
        self.assertTrue(self.app.get("/api/status").json["gaze"]["circle"])
        self.post("gaze/0/0")
        self.assertFalse(s.last_gaze["circle"])

    def test_disconnect_and_busy(self):
        self.post("disconnect")
        self.assertFalse(self.post("brightness/55")["ok"])
        self.assertTrue(self.post("reconnect")["ok"])
        with patch.dict(s.ota_job, running=True):
            for path in ("disconnect", "expr/sad", "ota/start", "brightness/78"):
                self.assertFalse(self.post(path)["ok"])
        self.assertTrue(self.post("brightness/55")["ok"])
        self.assertEqual(s.board_state["bright"], 55)

    def test_later_never_brings_reminder_forward(self):
        from time import time
        with s.reminders._lock:
            with patch.dict(s.reminders._state["sit"], enabled=True, next_at=time()+1800):
                reminder = s.reminders.snooze("sit", 10)
                self.assertAlmostEqual(reminder["next_in"], 2400, delta=2)

    def test_camera_overlay_does_not_change_photo(self):
        if not s.HAS_CAMERA:
            self.skipTest("OpenCV 未安装")
        import numpy as np
        camera = s.Camera()
        camera._frame = np.full((16, 16, 3), 175, dtype=np.uint8)
        plain = camera.snapshot()
        camera.set_preview(np.zeros_like(camera._frame))
        self.assertNotEqual(plain, camera.snapshot())
        self.assertEqual(plain, camera._clean_jpeg())
        camera.clear_preview()
        self.assertEqual(plain, camera.snapshot())

    def test_image_checks(self):
        image = bytearray(4096)
        image[0], image[12] = 0xe9, 9
        self.assertFalse(s.valid_image(image))
        image[32:36] = bytes.fromhex("3254cdab")
        self.assertTrue(s.valid_image(image))
        image[12] = 0
        self.assertFalse(s.valid_image(image))
        root = Path(__file__).resolve().parents[1]
        for folder in (root / "DeskPetFirmware" / "build", root / "build"):
            app = folder / "DeskPetFirmware.ino.bin"
            boot = folder / "DeskPetFirmware.ino.bootloader.bin"
            if app.is_file():
                self.assertTrue(s.valid_image(app.read_bytes()))
            if boot.is_file():
                self.assertFalse(s.valid_image(boot.read_bytes()))
        self.assertEqual(self.app.post("/api/ota/upload", data={
            "file": (io.BytesIO(bytes(4096)), "invalid.bin")}).status_code, 400)

    def test_binary_retry(self):
        # 模拟每个 244 B 包中 4 B 帧头。首轮只确认第一个包，第二轮从真实偏移恢复。
        async def run():
            payload = bytes(range(256)) * 3
            client = SimpleNamespace(mtu_size=247, write_gatt_char=AsyncMock())
            rx = SimpleNamespace(properties=["write-without-response"], max_write_without_response_size=244)
            ack = AsyncMock(side_effect=["OTASTATUS:active=1,got=240,size=768,err=none",
                                         "OTASTATUS:active=1,got=768,size=768,err=none"])
            with patch.object(s, "ble_client", client), patch.object(s, "ble_rx", rx), patch.object(s, "_ble_write", ack):
                self.assertEqual(await s._binary_window(payload, 0, 3), (240, 720))
                self.assertEqual(await s._binary_window(payload, 240, 3), (768, 768))
            packets = [c.args[1] for c in client.write_gatt_char.call_args_list]
            self.assertEqual([int.from_bytes(p[1:4], "little") for p in packets], [0, 240, 480, 240, 480, 720])
            self.assertTrue(all(len(p) <= 244 and p[0] == 242 for p in packets))
            self.assertEqual(b"".join(p[4:] for p in packets[0:1]+packets[3:]), payload)
        asyncio.run(run())

    @staticmethod
    def firmware(length=32671, noise=False):
        import random
        image = bytearray(random.Random(19).randbytes(length) if noise else bytes(length))
        image[0], image[12:14] = 0xe9, b"\x09\x00"
        image[32:36] = bytes.fromhex("3254cdab")
        return bytes(image)

    def test_z3_layout(self):
        import zlib
        for size in (1024, 16383, 16384, 16385, 32768, 32769, 100000):
            image = self.firmware(size, True)
            wire, at, raw = s.pack_firmware(image), 0, bytearray()
            while at < len(wire):
                n = int.from_bytes(wire[at:at+2], "little")
                self.assertTrue(8 <= n <= 16384 + 128)
                chunk = zlib.decompress(wire[at+2:at+2+n])
                self.assertEqual(len(chunk), min(16384, size-len(raw)))
                raw += chunk
                at += 2+n
            self.assertEqual(at, len(wire))
            self.assertEqual(raw, image)

    def simulate_upgrade(self, image, meta, *, force=False, cancel=False, reject=False):
        import tempfile
        import threading
        calls, chunks, event = [], [], threading.Event()

        def command(text, **_):
            calls.append(text)
            if text == "OTAMETA":
                return meta
            if text == "OTACAPS":
                return "OTACAPS:B2"
            if text.startswith("OTABEGIN:"):
                return "OK:OTABEGIN:READY"
            if text == "OTAEND" and reject:
                return "ERR:OTAEND:VERIFY"
            return "OK:" + text

        async def window(data, offset, count, packed):
            n = min(len(data), offset + count * 240)
            chunks.append((data[offset:n], packed))
            if cancel:
                event.set()
            return n, n

        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
                s, cmd=command, _binary_window=window, mode="ble", connected=lambda: True,
                run_ble=lambda coro, _: asyncio.run(coro), ota_cancel=event,
                ota_job={"running": True, "pct": 0}), patch("builtins.print"):
            path = Path(tmp) / "test.bin"
            path.write_bytes(image)
            s.ota_push_worker(path, force)
            self.assertFalse(s.ota_job["running"])
            return dict(s.ota_job), calls, chunks

    def test_z3_skip_and_force(self):
        image = self.firmware()
        digest = s.hashlib.md5(image).hexdigest()
        meta = "OK:OTAMETA:Z3:" + digest
        state, calls, parts = self.simulate_upgrade(image, meta)
        self.assertTrue(state["skipped"] and state["ok"])
        self.assertEqual((calls, parts), (["OTACAPS", "OTAMETA"], []))
        state, calls, parts = self.simulate_upgrade(image, meta, force=True)
        self.assertTrue(state["ok"])
        self.assertEqual(calls[2], f"OTABEGIN:{state['total']}:{digest}:Z3:{len(image)}")
        self.assertEqual(calls[-1], "OTAEND")
        self.assertTrue(all(packed for _, packed in parts))
        self.assertEqual(b"".join(part for part, _ in parts), s.pack_firmware(image))

    def test_z3_fallback(self):
        for image, meta in [(self.firmware(), "ERR:UNKNOWN"),
                            (self.firmware(noise=True), "OK:OTAMETA:Z3:" + "0"*32)]:
            state, calls, parts = self.simulate_upgrade(image, meta)
            self.assertTrue(state["ok"] and calls[2].endswith(":B2"))
            self.assertFalse(any(packed for _, packed in parts))
            self.assertEqual(b"".join(part for part, _ in parts), image)

    def test_z3_cancel_and_bad_md5(self):
        image, meta = self.firmware(), "OK:OTAMETA:Z3:" + "0"*32
        for cancel in (True, False):
            state, calls, _ = self.simulate_upgrade(image, meta, cancel=cancel, reject=not cancel)
            self.assertEqual(state["phase"], "cancelled" if cancel else "error")
            self.assertFalse(state["ok"])
            self.assertEqual(calls[-1], "OTACANCEL")
            self.assertEqual("OTAEND" in calls, not cancel)

    def test_z3_malformed_ack(self):
        async def run():
            client = SimpleNamespace(mtu_size=247, write_gatt_char=AsyncMock())
            rx = SimpleNamespace(properties=["write"])
            for msg in ("ERR:BAD_BLOCK", "OTASTATUS:active=1,got=260,size=500",
                        "OTASTATUS:active=1,got=240,size=999", "OTASTATUS:active=1,got=0,size=500"):
                with patch.multiple(s, ble_client=client, ble_rx=rx, _ble_write=AsyncMock(return_value=msg)):
                    with self.assertRaises(RuntimeError):
                        await s._binary_window(bytes(500), 10, 1, packed=True)
            self.assertEqual(client.write_gatt_char.call_args.args[1][:4], b"\xf3\x0a\x00\x00")
        asyncio.run(run())

    def test_defer_reminders_and_preserve_order(self):
        import reminders
        events, reason = [], ["专注中"]
        with patch.object(reminders.ReminderManager, "_load", return_value={}), \
                patch.object(reminders.ReminderManager, "_save"), \
                patch.object(reminders.threading.Thread, "start"), \
                patch.object(reminders.time, "time", return_value=1000) as now:
            manager = reminders.ReminderManager(events.append, hold=lambda: reason[0])
            manager.configure("sit", True, 45)
            manager.configure("water", True, 30)
            now.return_value = 4000
            manager._step()
            self.assertEqual(manager.status()["water"]["count"], 0)
            self.assertEqual(manager.trigger_now("sit"), "专注中")
            reason[0] = "安静模式中"
            manager._step()
            self.assertEqual(events, [])
            reason[0] = ""
            manager._step()
            manager._step()
            self.assertEqual(events, ["water"])
            self.assertTrue(manager.trigger_now("sit"))
            now.return_value += 18
            manager._step()
            self.assertEqual(events, ["water", "sit"])
            self.assertEqual(manager.status()["water"]["next_in"], 1782)

    def test_acknowledge_and_snooze(self):
        import reminders
        with patch.object(reminders.ReminderManager, "_load", return_value={}), \
                patch.object(reminders.ReminderManager, "_save"), \
                patch.object(reminders.threading.Thread, "start"), \
                patch.object(reminders.time, "time", return_value=1000) as now:
            manager = reminders.ReminderManager(lambda kind: self.fail(kind))
            with patch.object(s, "reminders", manager):
                self.assertFalse(self.post("reminders/water/done")["ok"])
                self.assertFalse(self.post("reminders/none/done")["ok"])
                manager.configure("water", True, 30)
                now.return_value += 1700
                self.assertEqual(manager.snooze("water", 10)["next_in"], 700)
                done = self.post("reminders/water/done")["reminder"]
                self.assertEqual((done["count"], done["completed"], done["next_in"]), (0, 1, 1800))
                now.return_value += 701
                manager._step()
                self.assertEqual(manager.status()["water"]["next_in"], 1099)

    def test_other_tab_cannot_change_expected_image(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.object(s, "OTA_FW_DIR", tmp), \
                patch.object(s.threading.Thread, "start") as run:
            def upload(n):
                return self.app.post("/api/ota/upload", data={
                    "file": (io.BytesIO(self.firmware(n)), "desk.bin")}).get_json()["md5"]
            first = upload(4096)
            current = upload(5120)
            for digest in (first, False, "", {}, "not-an-image"):
                self.assertFalse(self.app.post("/api/ota/start", json={
                    "md5": digest, "rewrite": True}).get_json()["ok"])
            run.assert_not_called()
            with patch.dict(s.ota_job):
                self.assertTrue(self.app.post("/api/ota/start", json={
                    "md5": current}).get_json()["ok"])
            run.assert_called_once()

if __name__ == "__main__":
    unittest.main()
