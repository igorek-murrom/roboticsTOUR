import argparse
from contextlib import ExitStack, nullcontext
from dataclasses import replace
import logging
from math import isfinite
import os
from pathlib import Path
from socket import gethostname
from time import monotonic
import tomllib

from .gpio import DEFAULT_CONFIG, Pins
from .lifecycle import stop_event, wait_for_button, wait_for_start
from .serial_link import POWER_LIMIT, STOPPED, open_serial


APP_DIR = Path(__file__).resolve().parents[1]
QUIT_KEYS = (ord("q"), ord("Q"), 27, 0xFF1B)
X11_INTERVAL = 0.25
SLOW_OPERATION = 0.5


class Robot:
    """Explicit operations for the user's task."""

    def __init__(self, resources, camera, link, stop, window, vision, show_mask, *, preview=False):
        self._resources = resources
        self._camera = camera
        self._stop = stop
        self._window = window
        self._window_open = False
        self._next_x11_frame = 0.0
        self._preview_enabled = preview
        self._preview = None
        self._frames = None
        self._link = link
        self._powers = STOPPED
        self.vision = vision
        self.show_mask = show_mask

    @property
    def stopped(self):
        return self._stop.is_set() or (self._link is not None and self._link.stop_requested)

    def read_frame(self):
        """Get one BGR frame, opening the camera on the first request."""
        if self.stopped:
            return None
        if self._frames is None:
            from .camera import open_camera, paced_frames

            logging.info("Opening %s camera", self._camera.source)
            camera = self._resources.enter_context(open_camera(self._camera))
            self._frames = paced_frames(camera, self._camera.fps, self._stop)
        started = monotonic()
        frame = next(self._frames, None)
        elapsed = monotonic() - started
        if elapsed > SLOW_OPERATION:
            logging.warning("Camera frame took %.2f s", elapsed)
        return frame

    def show_frame(self, frame):
        """Publish the supplied image to the selected preview."""
        if self.stopped:
            return
        if self._preview_enabled:
            if self._preview is None:
                from .preview import Preview

                self._preview = self._resources.enter_context(Preview())
                logging.info("Task preview: open Camera → Program frames in the panel")
            self._preview.publish(frame)
            return
        if self._window is None:
            return
        import cv2

        if not self._window_open:
            self._resources.callback(cv2.destroyAllWindows)
            self._window_open = True
        started = monotonic()
        redraw = started >= self._next_x11_frame
        # Pump key and close events on every call, even when skipping the image update.
        show_image(cv2, self._window, frame if redraw else None, self._stop, stop_on_space=True)
        finished = monotonic()
        if redraw:
            self._next_x11_frame = finished + X11_INTERVAL
        if finished - started > SLOW_OPERATION:
            logging.warning("X11 display took %.2f s. For a separate video stream, use --task --preview.",
                            finished - started)

    def read_serial(self, *, wait=False, fresh=False):
        """Read packets. With fresh=True, return only a packet parsed on this call."""
        if self.stopped:
            return None
        if self._link is None:
            return None
        if wait:
            return self._link.telemetry if self._link.wait_ready(poll=True) else None
        return self._link.read(fresh=fresh)

    @property
    def telemetry(self):
        return self._link.telemetry if self._link is not None else None

    @property
    def buttons(self):
        """Return the two Mega buttons (D31, D32) from the latest packet."""
        return self._link.buttons if self._link is not None else None

    @property
    def distances(self):
        """Distances (right D1, left D2) in millimeters, with None for errors."""
        telemetry = self.telemetry
        if telemetry is None:
            return None, None
        _, first, second = telemetry
        return (first if first >= 0 else None, second if second >= 0 else None)

    @property
    def sent_powers(self):
        return self._link.sent_powers if self._link is not None else None

    def move(self, left, right):
        """Prepare motor powers for the next send_serial() call."""
        if any(type(power) is not int or abs(power) > POWER_LIMIT for power in (left, right)):
            raise ValueError(f"Motor powers must be integers in -{POWER_LIMIT} to {POWER_LIMIT}")
        self._powers = (-right, -left)

    def stop_motors(self):
        """Prepare a zero-power command."""
        self._powers = STOPPED

    def send_serial(self):
        """Send the prepared powers once, after receiving the first packet."""
        if self._link is None:
            return False
        self._link.set_powers(*self._powers)
        return self._link.send()


def show_image(cv2, window, frame, stop, *, stop_on_space=False):
    if frame is not None:
        cv2.imshow(window, frame)
    key = cv2.waitKeyEx(1)
    if (key in QUIT_KEYS or (stop_on_space and key == ord(" "))
            or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1):
        stop.set()


def camera_settings(settings, args):
    from .camera import CameraOptions

    options = CameraOptions(**settings["camera"])
    options = replace(options, source=args.camera_source or options.source, file=args.camera_file)
    if (options.source == "file") != bool(options.file):
        raise ValueError("The file source requires --camera-file")
    if options.width <= 0 or options.height <= 0 or not isfinite(options.fps) or options.fps <= 0:
        raise ValueError("camera width, height and fps must be positive")
    vision = settings["vision"]
    if type(vision["upside_down"]) is not bool or not 0 < vision["bottom_fraction"] <= 1:
        raise ValueError("vision.upside_down must be true or false and bottom_fraction must be in (0, 1]")
    if not 0 < vision["min_color_percent"] <= 100:
        raise ValueError("vision.min_color_percent must be in (0, 100]")
    return options, vision


def run_manual(cv2, options, vision, stop, connection, power, window, show_mask):
    from .camera import open_camera, paced_frames
    from .vision import draw_camera_status, guess_color

    vision = vision.copy()
    upside_down = vision.pop("upside_down")
    bottom_fraction = vision.pop("bottom_fraction")
    previous_color = None
    try:
        with ExitStack() as stack:
            link = stack.enter_context(connection)
            controls = None
            if window is not None and link is not None:
                from .x11_controls import X11Controls

                logging.info("Connecting X11 keyboard")
                controls = stack.enter_context(X11Controls(window))

            logging.info("Opening %s camera", options.source)
            camera = stack.enter_context(open_camera(options))
            for frame in paced_frames(camera, options.fps, stop):
                if upside_down:
                    frame = cv2.rotate(frame, cv2.ROTATE_180)
                height = frame.shape[0]
                bottom = frame[height - max(1, round(height * bottom_fraction)):]
                color, shares, mask = guess_color(bottom, **vision)
                if color != previous_color:
                    logging.info("Camera color %s", color)
                    previous_color = color
                if window is not None:
                    image = draw_camera_status(bottom, color, shares,
                                               telemetry=link.telemetry if link else None,
                                               powers=link.sent_powers if link else None,
                                               mask=mask if show_mask else None)
                    show_image(cv2, window, image, stop)
                    if controls is not None and not stop.is_set():
                        link.set_powers(*controls.powers(power))
    finally:
        if window is not None:
            cv2.destroyAllWindows()


def run_task(task, options, vision, stop, connection, window, show_mask, *, preview=False):
    with connection as link:
        try:
            while not stop.is_set():
                if link is not None and not link.wait_for_mega_start():
                    break
                # Each run gets a fresh task and camera. Keep the port open to listen for D32.
                with ExitStack() as resources:
                    robot = Robot(resources, options, link, stop, window, vision, show_mask, preview=preview)
                    task(robot)
                if link is None or not link.stop_requested:
                    break
        except Exception as error:
            logging.exception("Task failed")
            raise RuntimeError(str(error)) from error
        finally:
            stop.set()


def argument_parser(*, add_help=True):
    parser = argparse.ArgumentParser(description="Robot program", add_help=add_help)
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--start-pin", type=int, help="BCM GPIO for a button to GND")
    start.add_argument("--start-button", help="Name of the button in the GPIO config")
    parser.add_argument("--pins", type=Path, default=DEFAULT_CONFIG, help="GPIO config file")
    parser.add_argument("--settings", type=Path, default=APP_DIR / "tournament.toml", help="Tournament settings TOML")
    parser.add_argument("--camera-source", choices=("csi", "usb", "synthetic", "file"),
                        help="Override the camera source from tournament.toml")
    parser.add_argument("--camera-file", help="Video path when the camera source is file")
    parser.add_argument("--task", action="store_true", help="Run main(robot) from app/main.py")
    parser.add_argument("--detect", action="store_true", help="Run color detection without X11")
    parser.add_argument("--show-mask", action="store_true", help="Show the selected color's HSV mask next to the video")
    parser.add_argument("--preview", action="store_true", help="Show task video in the panel via MJPEG instead of X11")
    serial = parser.add_mutually_exclusive_group()
    serial.add_argument("--serial-port", help="Override the controller port from tournament.toml")
    serial.add_argument("--no-serial", action="store_true", help="Run without opening a serial port")
    parser.add_argument("--serial-baud", type=int, help="Override the Serial baud rate")
    parser.add_argument("--power", type=int, help=f"Override the manual power (0–{POWER_LIMIT})")
    return parser


def load_settings(args):
    with args.settings.open("rb") as file:
        settings = tomllib.load(file)
    serial_settings = settings["serial"]
    serial_port = args.serial_port if args.serial_port is not None else serial_settings["port"]
    baud = args.serial_baud if args.serial_baud is not None else serial_settings["baud"]
    power = args.power if args.power is not None else serial_settings["manual_power"]
    if not isinstance(serial_port, str) or not serial_port:
        raise ValueError("Serial port must be a non-empty path")
    if type(baud) is not int or baud <= 0:
        raise ValueError("Serial baud rate must be a positive integer")
    if type(power) is not int or not 0 <= power <= POWER_LIMIT:
        raise ValueError(f"Manual power must be an integer between 0 and {POWER_LIMIT}")
    return settings, serial_port, baud, power


def run(task=None):
    parser = argument_parser()
    args = parser.parse_args()

    if args.preview and not args.task:
        parser.error("--preview requires --task")

    if args.task:
        if task is None:
            from main import main as task
    else:
        task = None

    try:
        settings, serial_port, baud, power = load_settings(args)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(f"{args.settings}: {error}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = stop_event()

    try:
        if args.start_pin is not None and not wait_for_start(args.start_pin, stop):
            return
        if args.start_button:
            with Pins.load(args.pins).button(args.start_button) as button:
                logging.info("Waiting for start button %s", args.start_button)
                if not wait_for_button(button, stop):
                    return
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"GPIO: {error}\n")
    if stop.is_set():
        return

    x11 = bool(os.environ.get("DISPLAY")) and not args.preview
    camera_enabled = x11 or args.detect or args.task
    use_serial = not args.no_serial and (camera_enabled or args.serial_port is not None)
    captures = Path(os.environ.get("ROBOT_ROOT", APP_DIR.parent)) / "captures"
    connection = (open_serial(serial_port, baud, stop, captures, automatic=task is None,
                              require_start_release=os.environ.get("ROBOT_AUTOSTART") == "1")
                  if use_serial else nullcontext())

    logging.info("Robot program started")
    try:
        if camera_enabled:
            if x11:
                os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
            import cv2

            cv2.setNumThreads(1)
            options, vision = camera_settings(settings, args)
            window = f"Robot camera [{gethostname()}:{os.getpid()}] (Q / Esc)" if x11 else None
            try:
                if task is not None:
                    run_task(task, options, vision, stop, connection, window, args.show_mask, preview=args.preview)
                else:
                    run_manual(cv2, options, vision, stop, connection, power, window, args.show_mask)
            except cv2.error as error:
                raise RuntimeError(f"OpenCV camera pipeline failed: {error}") from error
        else:
            with connection:
                stop.wait()
    except (KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"{args.settings}: {error}\n")
    except (ImportError, OSError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    finally:
        logging.info("Robot program stopped")


if __name__ == "__main__":
    run()
