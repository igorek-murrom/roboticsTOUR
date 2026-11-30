import argparse
import logging
from pathlib import Path

from robot.gpio import DEFAULT_CONFIG, Pins
from robot.lifecycle import stop_event, wait_for_button, wait_for_start


def main():
    parser = argparse.ArgumentParser(description="Robot program")
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--start-pin", type=int, help="BCM GPIO for a button to GND")
    start.add_argument("--start-button", help="Name of the button in the GPIO config")
    parser.add_argument("--pins", type=Path, default=DEFAULT_CONFIG, help="GPIO config file")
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
        # Replace this wait with the task loop after the technical briefing.
        stop.wait()
    finally:
        # Release your drivers and turn off outputs here.
        logging.info("Robot program stopped")


if __name__ == "__main__":
    main()
