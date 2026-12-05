import csv
import logging
import math
from contextlib import ExitStack, contextmanager
from datetime import datetime
from threading import Thread
from time import monotonic


DEFAULT_PORT = "/dev/serial0"
DEFAULT_BAUD = 115200
POWER_LIMIT = 100
STOPPED = (0, 0)
SEND_INTERVAL = 0.05
COMMAND_TIMEOUT = 0.4
TELEMETRY_TIMEOUT = 2.0
MAX_LINE_LENGTH = 128
CONTROLLER_START_TIMEOUT = 5.0


def parse_telemetry(line):
    if len(line) > MAX_LINE_LENGTH:
        return None
    try:
        color, first, second = line.decode("ascii").strip().split(",")
        color = color.strip()
        distances = float(first), float(second)
    except ValueError:
        return None
    if color and color.isprintable() and all(map(math.isfinite, distances)):
        return color, *distances
    return None


class SerialLink:
    def __init__(self, port, stop, distance_log=None):
        self.port = port
        self.stop = stop
        self.distance_log = distance_log
        self._command = (0.0, STOPPED)
        self._telemetry = (0.0, None)
        self._pending = b""
        self._discard_line = False
        self._started = monotonic()
        self.sent_powers = STOPPED
        self.error = None

    def set_powers(self, first, second):
        powers = tuple(max(-POWER_LIMIT, min(POWER_LIMIT, int(value))) for value in (first, second))
        self._command = monotonic() + COMMAND_TIMEOUT, powers

    @property
    def powers(self):
        deadline, powers = self._command
        if self.stop.is_set() or monotonic() >= deadline:
            return STOPPED
        return powers

    @property
    def telemetry(self):
        updated, values = self._telemetry
        if monotonic() - updated < TELEMETRY_TIMEOUT:
            return values
        return None

    def wait_ready(self, *, poll=False):
        # A USB-connected Mega may reboot when the port opens. Wait until it is sending packets.
        deadline = monotonic() + CONTROLLER_START_TIMEOUT
        while not self.stop.is_set():
            if (self.read() if poll else self.telemetry) is not None:
                return True
            if self.stop.wait(SEND_INTERVAL):
                return False
            if monotonic() >= deadline:
                raise RuntimeError("No telemetry from Mega. The task did not start.")
        return False

    def _send(self, powers):
        first, second = powers
        packet = f"{first},{second}\n".encode("ascii")
        if self.port.write(packet) != len(packet):
            raise OSError("Incomplete serial write")
        self.sent_powers = powers

    def send(self):
        # Bytes sent too early can keep the Mega bootloader from starting the sketch.
        if self._telemetry[1] is None:
            return False
        self._send(self.powers)
        return True

    def read(self, *, fresh=False):
        latest = None
        lines = (self._pending + self.port.read(4096)).split(b"\n")
        self._pending = lines.pop()
        for line in lines:
            if not self._discard_line:
                if line.startswith(b"# VL53L0X ") and len(line) <= MAX_LINE_LENGTH:
                    logging.info("Mega %s", line[2:].decode("ascii", errors="replace").strip())
                elif (values := parse_telemetry(line)) is not None:
                    received = monotonic()
                    elapsed = received - self._started
                    if self._telemetry[1] is None:
                        logging.info("Mega ready after %.1f s", elapsed)
                    self._telemetry = received, values
                    latest = values
                    if self.distance_log is not None:
                        self.distance_log.writerow((f"{elapsed:.3f}", *values[1:], *self.sent_powers))
            self._discard_line = False
        if len(self._pending) > MAX_LINE_LENGTH:
            self._pending = b""
            self._discard_line = True
        return latest if fresh else self.telemetry

    def finish(self):
        if self.sent_powers != STOPPED:
            try:
                self._send(STOPPED)
            except OSError as error:
                if self.error is None:
                    self.error = error

    def run(self):
        try:
            while not self.stop.wait(SEND_INTERVAL):
                ready = self._telemetry[1] is not None
                self.read()
                if ready:
                    self.send()
                elif self._telemetry[1] is not None:
                    self._send(STOPPED)
        except OSError as error:
            self.error = error
            self.stop.set()
        finally:
            self.finish()


@contextmanager
def open_serial(device, baud, stop, captures=None, *, automatic=True):
    try:
        import serial

        port = serial.Serial(device, baud, timeout=0, write_timeout=0.15, exclusive=True)
    except (ImportError, OSError, ValueError) as error:
        raise RuntimeError(f"Serial {device}: {error}") from error

    with ExitStack() as stack:
        stack.enter_context(port)
        logging.info("Serial %s at %d baud", device, baud)
        distance_log = None
        if captures is not None:
            captures.mkdir(parents=True, exist_ok=True)
            path = captures / datetime.now().strftime("distances-%Y%m%d-%H%M%S-%f.csv")
            file = stack.enter_context(path.open("x", encoding="utf-8", newline="", buffering=1))
            distance_log = csv.writer(file)
            distance_log.writerow(("elapsed_s", "distance1_mm", "distance2_mm", "left_power", "right_power"))
            logging.info("Recording distances to %s", path)
        link = SerialLink(port, stop, distance_log)
        thread = None
        if automatic:
            thread = Thread(target=link.run, name="robot-serial")
            thread.start()
        try:
            yield link
        finally:
            stop.set()
            if thread is None:
                link.finish()
            else:
                thread.join()
        if link.error is not None:
            raise RuntimeError(f"Serial {device}: {link.error}") from link.error
