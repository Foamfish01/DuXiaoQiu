# -*- coding: utf-8 -*-
"""
人脸追踪模块：用电脑摄像头检测人脸，算出「人看向哪个方向」，
转成 GAZE 坐标发给桌宠，让 NOMI 表情的眼睛跟着人转。

用法（在 server.py 里）：
    tracker = FaceTracker(send_fn)   # send_fn(cmd) 负责发给板子
    tracker.start()                  # 开追踪
    tracker.stop()                   # 关追踪
    tracker.snapshot()               # 取一帧 JPEG（给网页预览）

原理：
    检测画面里最大的人脸 -> 取两眼中心（或人脸中心）相对画面中心的偏移 ->
    归一化到 -100..100 -> 平滑 -> 每 60ms 发一次 GAZE:x:y
    这样人往左走，眼睛看左；人靠近，眼睛略微向下（模拟对视）。
"""
import io
import os
import threading
import time

import cv2
import numpy as np

# OpenCV 自带的正面人脸级联（无须额外下载）
CASCADE_PATH = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"


class FaceTracker:
    def __init__(self, send_fn, camera=0, cam=None):
        self.send_fn = send_fn          # 函数：send_fn("GAZE:x:y")
        self.camera = camera
        self.cam = cam                  # 全局 Camera 单例；有它就复用同一路摄像头，不再自己开
        self.owns_camera = cam is None  # 是否自己持有摄像头（旧模式兼容）
        self.cap = None
        self.thread = None
        self.running = False
        self.lock = threading.Lock()

        self.gx = 0.0                   # 平滑后的视线
        self.gy = 0.0
        self.target_x = 0.0
        self.target_y = 0.0
        self.sens = 1.0                 # 灵敏度倍率
        self.face_found = False
        self.face_box = None            # (x, y, w, h)
        self.frames = 0
        self.fps = 0.0
        self._last_fps_t = time.time()
        self._last_send = 0.0
        self._jpeg = None
        # 兼容 OpenCV 4.x（Haar 级联）和 5.x（改用 YuNet，需模型文件）
        self.cascade = None
        self.detector = None
        self.use_yunet = False
        if hasattr(cv2, "CascadeClassifier") and os.path.exists(CASCADE_PATH):
            self.cascade = cv2.CascadeClassifier(CASCADE_PATH)
        elif hasattr(cv2, "FaceDetectorYN_create"):
            model = os.path.join(os.path.dirname(__file__), "face_detection_yunet_2023mar.onnx")
            if os.path.exists(model):
                self.detector = cv2.FaceDetectorYN_create(model, "", (640, 480), 0.8)
                self.use_yunet = True
        self.error = ""

    # ---------- 生命周期 ----------
    def start(self):
        with self.lock:
            if self.running:
                return True, "已在追踪中"
            if self.cascade is None and self.detector is None:
                self.error = "OpenCV 版本不兼容且无人脸模型；请装 opencv-python==4.10.0.84"
                return False, self.error
            if self.cam is not None:
                # 新模式：复用全局摄像头。没开就自动开。
                if not self.cam.running:
                    ok, msg = self.cam.start()
                    if not ok:
                        self.error = msg
                        return False, msg
                self.error = ""
            else:
                # 旧模式：自己开摄像头（兼容单独使用 FaceTracker 的场景）
                try:
                    self.cap = cv2.VideoCapture(self.camera, cv2.CAP_DSHOW)
                    if not self.cap.isOpened():
                        self.cap = cv2.VideoCapture(self.camera)
                    if not self.cap.isOpened():
                        self.error = "摄像头打不开（可能被其它程序占用）"
                        return False, self.error
                    self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                    self.error = ""
                except Exception as e:
                    self.error = f"摄像头异常: {e}"
                    return False, self.error
            self.running = True
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
            return True, "追踪已开启"

    def stop(self, recenter=True):
        with self.lock:
            self.running = False
        if self.thread:
            self.thread.join(timeout=2)
            self.thread = None
        # 只有自己持有摄像头时才释放；复用模式下摄像头由全局 Camera 管理，不在这里关
        if self.owns_camera and self.cap:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        if self.cam is not None:
            self.cam.clear_preview()   # 恢复干净预览
        self.face_found = False
        if recenter:
            try:
                self.send_fn("GAZE:CENTER")
            except Exception:
                pass
        return True, "追踪已关闭"

    def set_sens(self, v):
        try:
            self.sens = max(0.3, min(2.0, float(v)))
            return True, self.sens
        except Exception:
            return False, self.sens

    # ---------- 主循环 ----------
    def _loop(self):
        previous = last_gaze = None
        while self.running:
            if self.cam is not None:
                # 复用全局摄像头：读缓存帧（不自己 read，避免抢设备）
                frame = self.cam.get_frame()
                if frame is None or frame is previous:
                    time.sleep(0.012)
                    continue
                previous = frame
                frame = frame.copy()  # 画框绝不能改相机的原始帧
            else:
                ok, frame = self.cap.read() if self.cap else (False, None)
                if not ok or frame is None:
                    time.sleep(0.05)
                    continue

            h, w = frame.shape[:2]
            faces = []   # 统一成 [(x, y, w, h), ...]
            if self.cascade is not None:
                scale = min(1., 480. / w)
                small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                limit = max(24, round(60 * scale))
                boxes = self.cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(limit, limit))
                faces = [tuple(round(v / scale) for v in box) for box in boxes]
            elif self.detector is not None:
                self.detector.setInputSize((w, h))
                _, det = self.detector.detect(frame)
                if det is not None:
                    faces = [(int(d[0]), int(d[1]), int(d[2]), int(d[3])) for d in det]

            self.face_found = len(faces) > 0
            if self.face_found:
                # 取最大的人脸
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                self.face_box = (int(x), int(y), int(fw), int(fh))
                face_cx = x + fw / 2.0
                face_cy = y + fh / 2.0

                # 水平：人脸中心偏左 -> 负（眼睛看左）
                nx = (face_cx - w / 2.0) / (w / 2.0)
                # 垂直：人脸偏高 -> 眼睛看上（图像和面板均向下为正）
                ny = (face_cy - h / 2.0) / (h / 2.0)

                # 人脸越近（框越大）映射越灵敏一点，模拟「对视更强」
                size_factor = min(1.4, max(0.7, (fw * fh) / (w * h) * 4.0))

                self.target_x = max(-100, min(100, nx * 100 * self.sens * size_factor))
                self.target_y = max(-100, min(100, ny * 100 * self.sens * size_factor))

                # 画框和准星给网页预览
                cv2.rectangle(frame, (x, y), (x + fw, y + fh), (78, 201, 176), 2)
                cv2.circle(frame, (int(face_cx), int(face_cy)), 5, (78, 201, 176), -1)
                cv2.putText(frame, "TRACKING", (10, 28), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (78, 201, 176), 2, cv2.LINE_AA)
            else:
                self.face_box = None
                # 没人：眼神缓慢回正（由板子 CIRCLE 模式接管更自然）
                self.target_x *= 0.9
                self.target_y *= 0.9
                cv2.putText(frame, "NO FACE", (10, 28), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (90, 90, 110), 2, cv2.LINE_AA)

            # 本地平滑（板子还有一层平滑，双保险防抖）
            self.gx += (self.target_x - self.gx) * 0.25
            self.gy += (self.target_y - self.gy) * 0.25

            # 每 60ms 发一次，避免刷屏
            now = time.time()
            point = (round(self.gx), round(self.gy))
            if now - self._last_send >= 0.06 and (point != last_gaze or now - self._last_send >= 1):
                try:
                    self.send_fn(f"GAZE:{point[0]}:{point[1]}")
                    last_gaze = point
                    self._last_send = now
                except Exception:
                    pass

            self.frames += 1
            if now - self._last_fps_t >= 1.0:
                self.fps = self.frames / (now - self._last_fps_t)
                self.frames = 0
                self._last_fps_t = now

            # 把画了框的帧回传给全局摄像头，供网页预览（独立预览模式没开追踪时也能看干净帧）
            if self.cam is not None:
                self.cam.set_preview(frame)
            else:
                # 存一份 JPEG 供网页预览（低质量省 CPU）
                try:
                    ret, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                    if ret:
                        with self.lock:
                            self._jpeg = buf.tobytes()
                except Exception:
                    pass

    # ---------- 给网页用 ----------
    def snapshot(self):
        with self.lock:
            return self._jpeg

    def status(self):
        return {
            "running": self.running,
            "face": self.face_found,
            "box": self.face_box,
            "gx": int(self.gx),
            "gy": int(self.gy),
            "sens": round(self.sens, 2),
            "fps": round(self.fps, 1),
            "error": self.error,
        }
