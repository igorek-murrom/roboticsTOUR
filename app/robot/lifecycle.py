import logging
import signal
from threading import Event


def stop_event():
    event = Event()

    def request_stop(_signum, _frame):
        event.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    return event


def wait_for_start(pin, stop):
    """Wait for a new press on an active-low button using a BCM pin number."""
    from .gpio import open_device

    with open_device("Button", pin, pull_up=True, bounce_time=0.05) as button:
        logging.info("Waiting for start button on BCM GPIO %d", pin)
        return wait_for_button(button, stop)


def wait_for_button(button, stop):
    # A button held while booting must be released before we arm.
    while button.is_pressed:
        if stop.wait(0.02):
            return False
    while not button.is_pressed:
        if stop.wait(0.02):
            return False
    return not stop.is_set()
