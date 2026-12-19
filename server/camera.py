# -*- coding: utf-8 -*-
"""
摄像头模块：独立管理电脑摄像头，支持
  1) 实时预览（MJPEG 单帧，网页轮询）
  2) 人脸追踪复用同一路摄像头（避免两个程序抢摄像头）
  3) 拍照保存到本地

设计要点：
  - 单实例 Camera，全局共用。人脸追踪器通过 get_frame() 取帧，不再自己开摄像头。
  - 后台线程持续取帧，缓存最新一帧；预览和追踪读同一帧，互不干扰。
  - 保险：如果某帧取不到，保留上一帧，画面不黑。
"""
import io
import os
import threading
import time

import cv2


class Camera:
    def __init__(self, index=0):
        self.index = index
        self.cap = None
        self.thread = None
        self.running = False
        self.lock = threading.Lock()
        self._frame = None          # 最新 BGR 帧
        self._jpeg = None           # 最新预览 JPEG（画了追踪框）
        self._jpeg_plain = None     # 干净帧 JPEG（拍照用）
        self.frames = 0
        self.fps = 0.0
        self._fps_t = time.time()
        self.error = ""
        self.width = 0
        self.height = 0

    # ---------- 生命周期 ----------
    def start(self, index=None):
        with self.lock:
            if self.running:
                # 已在跑，若指定了不同摄像头则先停再切
                if index is None or index == self.index:
                    return True, f"摄像头 {self.index} 已开启"
            if index is not None:
                self.index = int(index)
            try:
                cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(self.index)
                if not cap.isOpened():
                    self.error = f"摄像头 {self.index} 打不开（被占用或不存在）"
                    return False, self.error
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 30)
                # 切摄像头时先释放旧的
                if self.cap:
                    try:
                        self.cap.release()
                    except Exception:
                        pass
                self.cap = cap
                self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                self.error = ""
            except Exception as e:
                self.error = f"摄像头异常: {e}"
                return False, self.error
            self.running = True
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
            return True, f"摄像头 {self.index} 已开启（{self.width}×{self.height}）"

    def stop(self):
        with self.lock:
            self.running = False
        if self.thread:
            self.thread.join(timeout=2)
            self.thread = None
        cap = self.cap
        self.cap = None
        with self.lock:
            self._frame = None
            self._jpeg = None
            self._jpeg_plain = None
        if cap:
            try:
                cap.release()
            except Exception:
                pass
        return True, "摄像头已关闭"

    # ---------- 取帧 ----------
    def _loop(self):
        while self.running:
            cap = self.cap
            if not cap:
                time.sleep(0.05)
                continue
            try:
                ok, frame = cap.read()
            except Exception:
                ok, frame = False, None
            if not ok or frame is None:
                time.sleep(0.05)
                continue

            # 缓存原始帧（人脸追踪从这里读）
            with self.lock:
                self._frame = frame
                self._jpeg_plain = None
                self.frames += 1

            now = time.time()
            if now - self._fps_t >= 1.0:
                self.fps = self.frames / (now - self._fps_t)
                self.frames = 0
                self._fps_t = now
            time.sleep(0.01)

    def get_frame(self):
        """给人脸追踪用：返回最新 BGR 帧（引用，别改它）"""
        with self.lock:
            return self._frame

    def set_preview(self, frame):
        """人脸追踪把画了框的帧回传，供网页预览显示"""
        if frame is None:
            return
        try:
            ret, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ret:
                with self.lock:
                    self._jpeg = buf.tobytes()
        except Exception:
            pass

    def clear_preview(self):
        """追踪关闭时恢复干净预览"""
        with self.lock:
            self._jpeg = None

    def _clean_jpeg(self):
        # 只有预览或拍照需要干净帧，编码过程中不占用读帧锁。
        with self.lock:
            frame, cached = self._frame, self._jpeg_plain
        if cached or frame is None:
            return cached
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            return None
        data = buf.tobytes()
        with self.lock:
            if frame is self._frame:
                self._jpeg_plain = data
        return data

    def snapshot(self):
        with self.lock:
            annotated = self._jpeg
        return annotated or self._clean_jpeg()

    def photo(self, save_dir=None):
        """只读取采集线程的原始帧，不与其争用摄像头。"""
        data = self._clean_jpeg()
        if not data:
            return None, "还没有画面，请稍等再拍"
        if save_dir is None:
            save_dir = os.path.join(os.path.dirname(__file__), "photos")
        try:
            os.makedirs(save_dir, exist_ok=True)
            name = time.strftime("photo_%Y%m%d_%H%M%S.jpg")
            path = os.path.join(save_dir, name)
            with open(path, "wb") as f:
                f.write(data)
            return path, "已拍照"
        except Exception as e:
            return None, f"保存失败: {e}"

    def status(self):
        return {
            "running": self.running,
            "index": self.index,
            "width": self.width,
            "height": self.height,
            "fps": round(self.fps, 1),
            "error": self.error,
        }


def list_cameras(max_check=4):
    """探测可用摄像头（只试探，不占用）"""
    found = []
    for i in range(max_check):
        cap = None
        try:
            cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(i)
            if cap.isOpened():
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                found.append({"index": i, "width": w, "height": h})
        except Exception:
            pass
        finally:
            if cap:
                try:
                    cap.release()
                except Exception:
                    pass
        time.sleep(0.1)
    return found
