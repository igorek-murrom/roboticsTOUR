from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
from time import monotonic, sleep

import cv2
import numpy as np


@dataclass(frozen=True)
class CameraOptions:
    source: str = "csi"
    device: str = "0"
    file: str | None = None
    width: int = 320
    height: int = 240
    fps: float = 8.0


class CameraBusy(RuntimeError):
    """A cooperative process owns or is waiting for the physical camera."""


class CameraTimeout(RuntimeError):
    """The CSI driver stopped delivering frames."""


class DiagnosticFrames:
    def __init__(self, frames, check_priority):
        self.frames = frames
        self.check_priority = check_priority

    def __iter__(self):
        return self

    def __next__(self):
        self.check_priority()
        return next(self.frames)


def paced_frames(frames, fps, stop):
    delay = 1 / fps
    while not stop.is_set():
        started = monotonic()
        frame = next(frames, None)
        if frame is None:
            return
        yield frame
        remaining = max(0, delay - (monotonic() - started))
        if isinstance(frames, DiagnosticFrames):
            while remaining > 0 and not stop.is_set():
                frames.check_priority()
                stop.wait(min(remaining, 0.1))
                remaining = delay - (monotonic() - started)
        else:
            stop.wait(remaining)


@contextmanager
def open_camera(options: CameraOptions, *, diagnostic=False):
    """Yield BGR frames. Hardware capture through the launcher gives the app priority."""
    root = os.environ.get("ROBOT_ROOT")
    if not root or options.source not in ("csi", "usb"):
        with camera_source(options) as frames:
            yield frames
        return

    with camera_access(Path(root), diagnostic) as check_priority:
        with camera_source(options) as frames:
            yield DiagnosticFrames(frames, check_priority) if diagnostic else frames


@contextmanager
def camera_access(root, diagnostic):
    import fcntl

    def try_lock(file, lock=fcntl.LOCK_EX):
        try:
            fcntl.flock(file, lock | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def wait_for_lock(file, deadline):
        while not try_lock(file):
            if monotonic() >= deadline:
                raise CameraBusy("The physical camera is busy.")
            sleep(0.05)

    # Keep one hardware lock for every physical camera address. This also covers
    # USB device aliases and CSI/USB names that point at the same hardware.
    with (root / ".camera-app.lock").open("a") as app, (root / ".camera.lock").open("a") as hardware:
        if diagnostic:
            def check_priority():
                if not try_lock(app, fcntl.LOCK_SH):
                    raise CameraBusy("The robot program has requested the physical camera.")
                fcntl.flock(app, fcntl.LOCK_UN)

            check_priority()
            if not try_lock(hardware):
                raise CameraBusy("The physical camera is in use.")
            check_priority()
            yield check_priority
        else:
            # Announce the application before waiting for a diagnostic to yield.
            deadline = monotonic() + 6
            wait_for_lock(app, deadline)
            wait_for_lock(hardware, deadline)
            yield None


@contextmanager
def camera_source(options):
    if options.source == "synthetic":
        yield synthetic_frames(options.width, options.height)
    elif options.source == "csi":
        try:
            from picamera2 import Picamera2
        except ImportError as error:
            raise RuntimeError("Picamera2 unavailable. Run ./robotctl setup csi.") from error
        index = int(options.device)
        if not 0 <= index < len(Picamera2.global_camera_info()):
            raise RuntimeError(f"CSI camera {index} not found. Run ./robotctl doctor.")
        camera = Picamera2(index)
        try:
            # Picamera2's RGB888 format is stored BGR in the NumPy array.
            camera.configure(camera.create_video_configuration(
                main={"size": (options.width, options.height), "format": "RGB888"},
                controls={"FrameRate": options.fps},
            ))
            camera.start()
            frames = csi_frames(camera, max(3.0, 3 / options.fps))
            try:
                yield frames
            finally:
                frames.close()
        finally:
            camera.close()
    elif options.source in {"usb", "file"}:
        if options.source == "usb":
            device = int(options.device) if options.device.isdecimal() else options.device
            capture = cv2.VideoCapture(device, cv2.CAP_V4L2)
        else:
            if not options.file:
                raise ValueError("File source requires a video path.")
            device = options.file
            capture = cv2.VideoCapture(device)
        try:
            if not capture.isOpened():
                raise RuntimeError(f"Cannot open video source: {device}")
            if options.source == "usb":
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, options.width)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, options.height)
                capture.set(cv2.CAP_PROP_FPS, options.fps)
            yield video_frames(capture, is_file=options.source == "file")
        finally:
            capture.release()
    else:
        raise ValueError(f"Unknown camera source: {options.source}")


def csi_frames(camera, timeout):
    while True:
        try:
            yield camera.capture_array(wait=timeout)
        except TimeoutError as error:
            raise CameraTimeout(f"No CSI frame received within {timeout:g} seconds.") from error


def video_frames(capture, *, is_file):
    while True:
        ok, frame = capture.read()
        if not ok:
            if is_file:
                return
            raise RuntimeError("USB camera stopped returning frames.")
        yield frame


def synthetic_frames(width, height):
    frame_number = 0
    while True:
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        x = (frame_number * 5) % width
        cv2.circle(frame, (x, height // 2), max(1, height // 7), (0, 200, 255), -1)
        cv2.putText(frame, f"Test frame {frame_number}", (8, 24),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        yield frame
        frame_number += 1
