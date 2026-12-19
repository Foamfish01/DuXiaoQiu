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


if __name__ == "__main__":
    unittest.main()
