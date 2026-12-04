import argparse
import logging
import math
import os
from datetime import datetime
from pathlib import Path
from time import monotonic

import cv2

from .calibrate import calibrate_frames
from .camera import CameraBusy, CameraOptions, CameraTimeout, DiagnosticFrames, open_camera
from .lifecycle import stop_event
from .preview import Preview
from .vision import process_frame


def output_path(extension):
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return Path("captures") / f"{timestamp}.{extension}"


def save_image(frame):
    path = output_path("jpg")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), frame):
        raise RuntimeError(f"Cannot save {path}")
    logging.info("Saved %s", path)


def display_frame(frame, mode):
    if mode == "raw":
        return frame
    processed = process_frame(frame)
    if mode == "processed":
        return processed
    return cv2.hconcat((frame, processed))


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


def view_frames(frames, mode):
    window = "Robot camera (Q/Esc: close, S: save)"
    try:
        for frame in frames:
            image = display_frame(frame, mode)
            cv2.imshow(window, image)
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("s"):
                save_image(image)
    finally:
        cv2.destroyAllWindows()


def preview_frames(options, mode, port, stop):
    with Preview(port=port) as preview:
        logging.info("Browser preview listening on Pi loopback port %d", port)
        paused = ""
        while not stop.is_set():
            try:
                with open_camera(options, diagnostic=True) as source:
                    for frame in paced_frames(source, options.fps, stop):
                        preview.publish(display_frame(frame, mode))
                        if paused:
                            logging.info("Diagnostic preview resumed")
                            paused = ""
                return
            except (CameraBusy, CameraTimeout) as error:
                preview.clear()
                reason = str(error)
                if paused != reason:
                    logging.info("Diagnostic preview paused: %s", reason)
                    paused = reason
                stop.wait(0.3 if isinstance(error, CameraBusy) else 1.0)


def record_frames(frames, mode, fps, seconds):
    frame = next(frames, None)
    if frame is None:
        raise RuntimeError("No frames to record.")
    image = display_frame(frame, mode)
    path = output_path("avi")
    path.parent.mkdir(parents=True, exist_ok=True)
    height, width = image.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    count = 0
    try:
        if not writer.isOpened():
            raise RuntimeError(f"Cannot open video writer for {path}")
        writer.write(image)
        count = 1
        deadline = monotonic() + seconds
        for frame in frames:
            if monotonic() >= deadline:
                break
            writer.write(display_frame(frame, mode))
            count += 1
    finally:
        writer.release()
    logging.info("Saved %s (%d frames)", path, count)


def parse_args():
    parser = argparse.ArgumentParser(description="Robot camera diagnostics")
    parser.add_argument("action", choices=("view", "preview", "snapshot", "record", "calibrate"))
    parser.add_argument("--source", choices=("csi", "usb", "file", "synthetic"), default="csi")
    parser.add_argument("--device", default="0", help="Camera index or USB /dev/video path")
    parser.add_argument("--file", help="Video path for --source file")
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=240)
    parser.add_argument("--fps", type=float, default=8)
    parser.add_argument("--mode", choices=("raw", "processed", "both"))
    parser.add_argument("--seconds", type=float, default=5, help="Recording duration")
    parser.add_argument("--port", type=int, default=8765, help="Loopback port for preview")
    args = parser.parse_args()
    if args.source == "file" and not args.file:
        parser.error("--source file requires --file")
    if args.width < 1 or args.height < 1:
        parser.error("width and height must be positive")
    if not math.isfinite(args.fps) or args.fps <= 0:
        parser.error("fps must be positive and finite")
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("seconds must be positive and finite")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.mode is None:
        args.mode = "both" if args.action in {"view", "preview"} else "raw"
    return args


def main():
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.action in {"view", "calibrate"} and not os.environ.get("DISPLAY"):
        logging.error("No X11 DISPLAY. Start an X server on your computer, or use ./robotctl preview.")
        return 1

    # Avoid OpenCV spreading small image operations across cores on the Pi.
    cv2.setNumThreads(1)
    stop = stop_event()
    options = CameraOptions(args.source, args.device, args.file, args.width, args.height, args.fps)
    try:
        if args.action == "preview":
            preview_frames(options, args.mode, args.port, stop)
            return 0
        with open_camera(options, diagnostic=True) as source:
            frames = paced_frames(source, args.fps, stop)
            if args.action == "view":
                view_frames(frames, args.mode)
            elif args.action == "calibrate":
                calibrate_frames(frames)
            elif args.action == "record":
                record_frames(frames, args.mode, args.fps, args.seconds)
            else:
                frame = next(frames, None)
                if frame is None:
                    raise RuntimeError("No frame to save.")
                save_image(display_frame(frame, args.mode))
    except (RuntimeError, ValueError, OSError, cv2.error) as error:
        logging.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
