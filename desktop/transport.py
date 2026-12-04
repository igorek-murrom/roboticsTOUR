import os
import re
import signal
import socket
import subprocess
from collections import deque
from contextlib import ExitStack
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from urllib.request import ProxyHandler, build_opener

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
HOST_PATTERN = re.compile(r"(?:[a-zA-Z0-9_.-]+@)?[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
MAX_JPEG_BYTES = 2 * 1024 * 1024


class Command:
    def __init__(self, host, args, *, lease=False, timeout=None, port=None, app_port=None):
        env = dict(os.environ, ROBOT_HOST=host, ROBOT_BATCH="1")
        if port is not None:
            env["ROBOT_PREVIEW_PORT"] = str(port)
        if app_port is not None:
            env["ROBOT_APP_PREVIEW_PORT"] = str(app_port)
        self.args = args
        self.started = monotonic()
        self.timeout = timeout
        self.lease = lease
        self.last_heartbeat = 0.0
        self.cancelled_at = None
        self.timed_out = False
        self.output = deque(maxlen=256)
        self.output_lock = Lock()
        self.eof = Event()
        self.process = subprocess.Popen(
            [str(ROOT / "robotctl"), *args],
            cwd=ROOT, env=env, stdin=subprocess.PIPE if lease else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if lease:
            os.set_blocking(self.process.stdin.fileno(), False)
            self.heartbeat(self.started)
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        with self.process.stdout as output:
            try:
                while chunk := output.readline(4096):
                    with self.output_lock:
                        self.output.append(chunk.decode("utf-8", errors="replace"))
            finally:
                self.eof.set()

    def drain(self):
        with self.output_lock:
            output = "".join(self.output)
            self.output.clear()
        return output

    def heartbeat(self, now):
        if not self.lease or self.cancelled_at is not None or now - self.last_heartbeat < 2:
            return
        self.last_heartbeat = now
        try:
            os.write(self.process.stdin.fileno(), b"\n")
        except (BrokenPipeError, BlockingIOError):
            pass

    def cancel(self):
        if self.cancelled_at is not None:
            return
        self.cancelled_at = monotonic()
        if self.lease:
            self.process.stdin.close()
        else:
            self._signal(signal.SIGTERM)

    def _signal(self, sig):
        if self.process.poll() is not None and self.eof.is_set():
            return
        try:
            os.killpg(self.process.pid, sig)
        except ProcessLookupError:
            pass

    def update(self, now):
        self.heartbeat(now)
        if self.cancelled_at is not None and now - self.cancelled_at > 3:
            self._signal(signal.SIGKILL)
        elif self.cancelled_at is None and self.timeout is not None and now - self.started > self.timeout:
            self.timed_out = True
            self.cancel()

    def result(self):
        code = self.process.poll()
        if code is None or not self.eof.is_set():
            return None
        if self.lease:
            self.process.stdin.close()
        return code


def local_ports(count):
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return tuple(sock.getsockname()[1] for sock in sockets)


def read_mjpeg(stream):
    """Read the fixed-length JPEG parts produced by robot.preview."""
    while True:
        boundary = stream.readline(4096)
        if not boundary:
            return
        if boundary.strip() != b"--frame":
            continue
        length = 0
        while True:
            header = stream.readline(4096)
            if not header:
                return
            if not header.strip():
                break
            if header.lower().startswith(b"content-length:"):
                length = int(header.split(b":", 1)[1])
        if not 0 < length <= MAX_JPEG_BYTES:
            raise ValueError(f"Invalid frame size: {length}")
        frame = stream.read(length)
        if len(frame) != length:
            return
        yield frame


class Video:
    def __init__(self, port):
        self.stop = Event()
        self.frame_lock = Lock()
        self.latest = None
        self.url = f"http://127.0.0.1:{port}/stream.mjpg"
        Thread(target=self._receive, daemon=True).start()

    def _receive(self):
        opener = build_opener(ProxyHandler({}))
        while not self.stop.is_set():
            try:
                with opener.open(self.url, timeout=3) as response:
                    if response.headers.get_content_type() != "multipart/x-mixed-replace":
                        raise ValueError("Unexpected video response")
                    for jpeg in read_mjpeg(response):
                        if self.stop.is_set():
                            return
                        with Image.open(BytesIO(jpeg), formats=("JPEG",)) as encoded:
                            image = encoded.convert("RGB")
                        with self.frame_lock:
                            self.latest = monotonic(), image
            except (OSError, ValueError, HTTPException, Image.DecompressionBombError):
                pass
            self.stop.wait(1.5)

    def frame(self):
        with self.frame_lock:
            latest = self.latest
            self.latest = None
        return latest
