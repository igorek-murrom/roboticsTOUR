import argparse
import logging
import os
from pathlib import Path

from robot.gpio import DEFAULT_CONFIG, Pins
from robot.lifecycle import stop_event, wait_for_button, wait_for_start


def show_camera(source, stop):
    import cv2

    from robot.camera import CameraOptions, open_camera
    from robot.camera_cli import paced_frames

    cv2.setNumThreads(1)
    options = CameraOptions(source=source)
    window = "Robot camera (q / Esc)"
    try:
        with open_camera(options) as camera:
            for index, frame in enumerate(paced_frames(camera, options.fps, stop)):
                # Insert your frame processing here before displaying the result.
                cv2.imshow(window, frame)
                key = cv2.waitKey(1) & 0xFF
                if index == 0:
                    logging.info("Displaying %s camera in X11", source)
                if key in (27, ord("q")) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                    break
    except cv2.error as error:
        raise RuntimeError(f"OpenCV window failed: {error}") from error
    finally:
        cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description="Robot program")
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--start-pin", type=int, help="BCM GPIO for a button to GND")
    start.add_argument("--start-button", help="Name of the button in the GPIO config")
    parser.add_argument("--pins", type=Path, default=DEFAULT_CONFIG, help="GPIO config file")
    parser.add_argument("--camera-source", choices=("csi", "usb", "synthetic"), default="csi",
                        help="Camera shown when running with X11")
    args = parser.parse_args()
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

    logging.info("Robot program started")
    try:
        if os.environ.get("DISPLAY"):
            show_camera(args.camera_source, stop)
        else:
            # Replace this wait with the headless task loop.
            stop.wait()
    except (ImportError, OSError, RuntimeError) as error:
        parser.exit(1, f"Camera: {error}\n")
    finally:
        # Release your drivers and turn off outputs here.
        logging.info("Robot program stopped")


if __name__ == "__main__":
    main()
