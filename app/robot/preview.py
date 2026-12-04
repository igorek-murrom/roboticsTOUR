from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from select import select
from socket import MSG_PEEK
from threading import Condition, Thread
from time import monotonic
from urllib.parse import urlsplit

import cv2


PAGE = b"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Robot camera</title>
<style>body{margin:2rem auto;padding:0 1rem;max-width:70rem;background:#15191f;color:#eee;
font:1rem system-ui} img{max-width:100%;height:auto}</style>
<h1>Robot camera</h1><img src="/stream.mjpg" alt="Live camera frames">
</html>"""


class Preview:
    """Publish OpenCV frames to a loopback-only browser preview."""

    def __init__(self, port=8765, quality=70):
        self.quality = quality
        self.condition = Condition()
        self.frame_number = 0
        self.jpeg = b""
        self.published_at = 0.0
        self.closed = False
        self.server = ThreadingHTTPServer(("127.0.0.1", port), PreviewHandler)
        self.server.preview = self
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_error):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def publish(self, frame):
        ok, image = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            raise RuntimeError("Cannot encode preview frame.")
        with self.condition:
            self.jpeg = image.tobytes()
            self.published_at = monotonic()
            self.frame_number += 1
            self.condition.notify_all()

    def clear(self):
        """Remove the cached image while its source is paused."""
        with self.condition:
            self.jpeg = b""
            self.condition.notify_all()


class PreviewHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        try:
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGE)))
                self.end_headers()
                self.wfile.write(PAGE)
            elif path == "/stream.mjpg":
                self.stream_frames()
            else:
                self.send_error(404)
        except OSError:
            # Browsers can disconnect while a frame is being sent.
            return

    def stream_frames(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        preview = self.server.preview
        seen = 0
        while True:
            with preview.condition:
                ready = preview.condition.wait_for(
                    lambda: preview.closed or (preview.jpeg and preview.frame_number != seen
                                               and monotonic() - preview.published_at < 3),
                    timeout=1.0,
                )
                if preview.closed:
                    return
                if ready:
                    seen = preview.frame_number
                    jpeg = preview.jpeg
            if not ready:
                # Clients can close their tunnels while waiting for a paused camera.
                readable, _, _ = select([self.connection], [], [], 0)
                if readable and not self.connection.recv(1, MSG_PEEK):
                    return
                continue
            header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n"
            self.wfile.write(header.encode("ascii") + jpeg + b"\r\n")
