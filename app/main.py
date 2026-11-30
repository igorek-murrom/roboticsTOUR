import argparse
import logging

from robot.lifecycle import stop_event, wait_for_start


def main():
    parser = argparse.ArgumentParser(description="Robot program")
    parser.add_argument("--start-pin", type=int, help="BCM GPIO for a button to GND")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = stop_event()

    if args.start_pin is not None and not wait_for_start(args.start_pin, stop):
        return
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
